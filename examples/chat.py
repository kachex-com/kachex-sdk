"""Run an interactive chat with a kachex workspace."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sdk_source = Path(__file__).resolve().parents[1] / "src"
if sdk_source.is_dir():
    sys.path.insert(0, str(sdk_source))

from kachex_chat_sdk import KachexChatClient, KachexSDKError


def required_environment(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"Set {name} before running this example")
    return value


def print_history(messages: list[dict[str, object]]) -> None:
    for message in messages:
        print()
        role = str(message.get("role", "message")).capitalize()
        content = message.get("content", "")
        print(f"{role}: {content}")
        snippets = message.get("snippets", [])
        if isinstance(snippets, list):
            for snippet in snippets:
                if isinstance(snippet, dict):
                    print(f"Source: {snippet.get('name', 'Unknown')}")
        print()


def main() -> int:
    parser = argparse.ArgumentParser(description="Chat with kachex")
    parser.add_argument("--chat-id", type=int, help="Resume an existing chat")
    arguments = parser.parse_args()

    try:
        client = KachexChatClient(
            os.environ.get("KACHEX_API_URL") or "https://kachex.com",
            email=required_environment("KACHEX_EMAIL"),
            api_key=required_environment("KACHEX_API_KEY"),
        )

        if arguments.chat_id is not None:
            chat_client = client.resume_chat(arguments.chat_id)
            print("Resumed saved chat. Type /quit to exit, or /summary for a summary.")
            print_history(chat_client.history)
        else:
            workspace_name = required_environment("KACHEX_WORKSPACE")
            workspace = client.get_workspace(workspace_name)
            chat_client = client.create_chat(workspace)
            print(f"Starting chat in workspace {workspace_name}. Type /quit to exit.")

        while True:
            try:
                print()
                message = input("You: ").strip()
            except EOFError:
                print()
                return 0

            if not message:
                continue
            if message == "/quit":
                return 0
            if message == "/summary":
                if not chat_client.history:
                    print("Send a message before requesting a summary.")
                else:
                    print(chat_client.summarize())
                continue

            answer, snippets = chat_client.message(message)
            print(f"Assistant: {answer}")
            for snippet in snippets:
                print(f"Source: {snippet.get('name', 'Unknown')}")
            print()
    except (KachexSDKError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
