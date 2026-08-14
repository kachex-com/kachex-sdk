"""Client for kachex chat and workspace REST endpoints."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from .direct_identifiers import find_direct_identifier


class KachexSDKError(RuntimeError):
    """Base error for kachex SDK failures."""


class DirectIdentifierError(KachexSDKError):
    """Raised when a local regex guardrail finds a possible direct identifier."""

    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(f"Possible direct identifier detected ({category}); message was not sent.")


class KachexAuthenticationError(KachexSDKError):
    """Raised when API key authentication or permission check fails."""


class KachexAPIError(KachexSDKError):
    """Raised when kachex REST API returns an error response."""

    def __init__(self, method: str, endpoint: str, status: int, detail: str) -> None:
        self.method = method
        self.endpoint = endpoint
        self.status = status
        self.detail = detail
        super().__init__(f"{method} {endpoint} failed with HTTP {status}: {detail}")


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise KachexSDKError(
            "API key requests do not follow redirects; configure the final server URL"
        )


@dataclass(frozen=True)
class KachexWorkspace:
    """Workspace selection accepted by KachexChatClient.create_chat()."""

    id: str
    name: str


class KachexChatClient:
    """Call kachex chat endpoints with an account email and API key."""

    def __init__(
        self,
        base_url: str = "https://kachex.com",
        *,
        email: str,
        api_key: str,
        timeout: float = 30.0,
    ) -> None:
        parsed_url = urlparse(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError("base_url must be an HTTP or HTTPS URL")
        if not email or not api_key:
            raise KachexAuthenticationError("API key authentication requires email and api_key")
        if any(character in value for value in (email, api_key) for character in "\r\n"):
            raise KachexAuthenticationError("API key credentials contain invalid header characters")
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._email = email
        self._api_key = api_key
        self._opener = build_opener(_NoRedirectHandler())

    def available_workspaces(self) -> list[KachexWorkspace]:
        """List workspaces visible to this API key."""
        response = self._request("GET", "/api/v1/workspace")
        if not isinstance(response, list) or not all(isinstance(item, dict) for item in response):
            raise KachexSDKError("Workspace response is not an array of objects")
        workspaces = []
        for item in response:
            workspace_id = item.get("id")
            name = item.get("name")
            if (
                not isinstance(workspace_id, str)
                or not isinstance(name, str)
            ):
                raise KachexSDKError("Workspace response contains an invalid workspace")
            try:
                workspace_id = str(UUID(workspace_id))
            except ValueError as error:
                raise KachexSDKError("Workspace response contains an invalid workspace ID") from error
            workspaces.append(KachexWorkspace(workspace_id, name))
        return workspaces

    def get_workspace(self, workspace_name: str) -> KachexWorkspace:
        """Find an accessible workspace by name."""
        if not isinstance(workspace_name, str) or not workspace_name.strip():
            raise KachexSDKError("Workspace name must not be empty")
        normalized_name = workspace_name.strip()
        aggregate = normalized_name.upper()
        if aggregate == "ALL":
            return KachexWorkspace("ALL", "ALL")
        if aggregate == "ALL_SHARED":
            return KachexWorkspace("ALL_SHARED", "ALL_SHARED")

        matches = [
            workspace
            for workspace in self.available_workspaces()
            if workspace.name == normalized_name
        ]
        if not matches:
            raise KachexSDKError(f"Workspace not found: {workspace_name}")
        if len(matches) > 1:
            raise KachexSDKError(f"Workspace name is ambiguous: {workspace_name}")
        return matches[0]

    def create_chat(self, workspace: KachexWorkspace) -> KachexChat:
        """Create a chat session for workspace. Server chat is created on first message."""
        if not isinstance(workspace, KachexWorkspace):
            raise KachexSDKError("workspace must be a KachexWorkspace")
        if not isinstance(workspace.id, str):
            raise KachexSDKError("Workspace ID must be a UUID or virtual workspace name")
        if workspace.id not in {"ALL", "ALL_SHARED"}:
            try:
                UUID(workspace.id)
            except ValueError as error:
                raise KachexSDKError("Workspace ID is invalid") from error
        return KachexChat(self, workspace=workspace)

    def list_chats(self) -> list[dict[str, Any]]:
        """List saved chats visible to this account and API key."""
        response = self._request("GET", "/api/v1/chat")
        if not isinstance(response, list) or not all(isinstance(item, dict) for item in response):
            raise KachexSDKError("Chat list response is not an array of objects")
        return response

    def get_chat(self, chat_id: str) -> dict[str, Any]:
        """Return one saved chat, including messages and source references."""
        self._validate_chat_id(chat_id)
        return self._chat_object(self._request("GET", f"/api/v1/chat/{chat_id}"))

    def resume_chat(self, chat_id: str) -> KachexChat:
        """Load a saved chat session. Read prior messages from session.history."""
        self._validate_chat_id(chat_id)
        chat = self.get_chat(chat_id)
        actual_chat_id = self._response_chat_id(chat)
        if actual_chat_id != chat_id:
            raise KachexSDKError("Chat response ID does not match requested chat")
        return KachexChat(self, chat_id=chat_id, history=self._chat_messages(chat))

    def _request(
        self,
        method: str,
        endpoint: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        headers = {
            "Accept": "application/json",
            "X-API-Email": self._email,
            "X-API-Key": self._api_key,
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")

        request = Request(
            self.base_url + endpoint,
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                body = response.read()
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            if error.code in {401, 403}:
                raise KachexAuthenticationError(
                    f"{method} {endpoint} failed with HTTP {error.code}: {detail}"
                ) from error
            raise KachexAPIError(method, endpoint, error.code, detail) from error
        except URLError as error:
            raise KachexSDKError(f"{method} {endpoint} failed: {error.reason}") from error

        if not body:
            return None
        try:
            return json.loads(body)
        except json.JSONDecodeError as error:
            raise KachexSDKError(f"{method} {endpoint} returned invalid JSON") from error

    @staticmethod
    def _validate_chat_id(chat_id: str) -> None:
        if not isinstance(chat_id, str):
            raise KachexSDKError("Chat ID must be a UUID")
        try:
            UUID(chat_id)
        except ValueError as error:
            raise KachexSDKError("Chat ID must be a UUID") from error

    @staticmethod
    def _chat_object(response: Any) -> dict[str, Any]:
        if not isinstance(response, dict):
            raise KachexSDKError("Chat response is not an object")
        return response

    @classmethod
    def _response_chat_id(cls, response: dict[str, Any]) -> str:
        try:
            chat_id = response["id"]
        except KeyError as error:
            raise KachexSDKError("Chat response lacks an ID") from error
        cls._validate_chat_id(chat_id)
        return str(UUID(chat_id))

    @staticmethod
    def _chat_messages(chat: dict[str, Any]) -> list[dict[str, Any]]:
        messages = chat.get("messages")
        if not isinstance(messages, list) or not all(isinstance(item, dict) for item in messages):
            raise KachexSDKError("Chat response lacks messages")
        return messages

    @staticmethod
    def _answer_and_snippets(chat: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        messages = chat.get("messages")
        if not isinstance(messages, list):
            raise KachexSDKError("Chat response lacks messages")
        for message in reversed(messages):
            if not isinstance(message, dict) or message.get("role") != "assistant":
                continue
            answer = message.get("content")
            snippets = message.get("snippets", [])
            if not isinstance(answer, str):
                raise KachexSDKError("Assistant message lacks answer text")
            if snippets is None:
                snippets = []
            if not isinstance(snippets, list) or not all(isinstance(item, dict) for item in snippets):
                raise KachexSDKError("Assistant message contains invalid snippets")
            return answer, snippets
        raise KachexSDKError("Chat response lacks an assistant message")


class KachexChat:
    """One chat session. The server chat ID stays private to this object."""

    def __init__(
        self,
        client: KachexChatClient,
        *,
        workspace: KachexWorkspace | None = None,
        chat_id: str | None = None,
        history: list[dict[str, Any]] | None = None,
    ) -> None:
        self._client = client
        self._workspace = workspace
        self._chat_id = chat_id
        self._history = list(history or [])
        self._deleted = False

    @property
    def history(self) -> list[dict[str, Any]]:
        """Return saved messages loaded by resume_chat() or latest message()."""
        return list(self._history)

    def message(self, message: str) -> tuple[str, list[dict[str, Any]]]:
        """Send message. Return assistant answer and supporting snippets."""
        if self._deleted:
            raise KachexSDKError("Chat has been deleted")
        if not isinstance(message, str):
            raise KachexSDKError("Message must be text")
        category = find_direct_identifier(message)
        if category:
            raise DirectIdentifierError(category)

        if self._chat_id is None:
            if self._workspace is None:
                raise KachexSDKError("Chat has no workspace")
            response = self._client._request(
                "POST",
                "/api/v1/chat",
                {"workspaceId": self._workspace.id, "message": message},
            )
        else:
            response = self._client._request(
                "POST",
                f"/api/v1/chat/{self._chat_id}/messages",
                {"message": message},
            )

        chat = self._client._chat_object(response)
        chat_id = self._client._response_chat_id(chat)
        history = self._client._chat_messages(chat)
        answer_and_snippets = self._client._answer_and_snippets(chat)
        self._chat_id = chat_id
        self._history = history
        return answer_and_snippets

    def summarize(self) -> str:
        """Return a Markdown summary for this saved chat."""
        chat_id = self._require_chat_id()
        response = self._client._request("POST", f"/api/v1/chat/{chat_id}/summary", {})
        if not isinstance(response, dict) or not isinstance(response.get("content"), str):
            raise KachexSDKError("Chat summary response lacks content")
        return response["content"]

    def delete(self) -> None:
        """Delete this saved chat."""
        chat_id = self._require_chat_id()
        self._client._request("DELETE", f"/api/v1/chat/{chat_id}")
        self._chat_id = None
        self._history = []
        self._deleted = True

    def _require_chat_id(self) -> str:
        if self._deleted:
            raise KachexSDKError("Chat has been deleted")
        if self._chat_id is None:
            raise KachexSDKError("Send a message before using this chat")
        return self._chat_id
