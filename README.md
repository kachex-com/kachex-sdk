# kachex-sdk

Standalone Python SDK for the kachex chat REST API. It uses standard-library
HTTP support and requires no runtime dependencies.

## Install

```sh
python -m pip install ./kachex-sdk
```

## Create and continue chat

Create an API key in **Account → API keys**. Enable its separate **Chat**
permission and choose the workspace scope the key needs. Chat calls store
conversation history and use the account's chat quota.

```python
import os

from kachex_chat_sdk import KachexChatClient

client = KachexChatClient(
    email=os.environ["KACHEX_EMAIL"],
    api_key=os.environ["KACHEX_API_KEY"],
)

for workspace in client.available_workspaces():
    print(workspace.name)

workspace = client.get_workspace("product")
chat_client = client.create_chat(workspace)
answer, snippets = chat_client.message("Summarize the product notes")
print(answer)
for snippet in snippets:
    print(snippet["name"])

answer, snippets = chat_client.message("What are the main risks?")
print(answer)
```

SDK defaults to `https://kachex.com`. Set `KACHEX_API_URL` only to override
server URL, such as for local development.

`available_workspaces()` lists workspaces allowed by the API key. Use
`get_workspace(name)` to select one. `create_chat(workspace)` returns a chat
session, and `chat_client.message(text)` returns `(answer, snippets)`. The session keeps
chat ID private. Server saves chat after first message.

Call `resume_chat(chat_id)` to continue saved chat. It returns a chat session
with prior messages in `chat_client.history`.

Before sending a message, the SDK checks for possible direct identifiers using
the same conservative regex categories as the website and document CLI. A match
raises `DirectIdentifierError` with the category only; the matched value is not
included in the error message, and no request is sent. German insurance and tax
numbers require their labels. ICD-10 codes require nearby person and diagnosis
context to avoid blocking ordinary code examples.

Use `"ALL"` or `"ALL_SHARED"` as workspace name for aggregate workspace IDs.
Keys with `SELECTED` scope cannot use aggregate chat selections. `ALL_SHARED`
keys cannot select `ALL`.

## Other methods

`list_chats()` lists accessible chats. `get_chat(chat_id)` returns a transcript.
Use `chat_client.summarize()` for a Markdown summary and `chat_client.delete()` to delete chat
history. `available_workspaces()` lists workspaces visible to the key.

## Interactive example

From the repository checkout, run the example directly. It loads the SDK from
`src/`. In another project, install the SDK first. Set API credentials and
choose a workspace:

```sh
export KACHEX_EMAIL='you@example.com'
export KACHEX_API_KEY='kx_...'
export KACHEX_WORKSPACE='default' # Make sure the api token has Chat + <Workspace> permissions

python kachex-sdk/examples/chat.py
```

Set `KACHEX_API_URL` only when you need to override default server URL.

Pass `--chat-id 123` to resume saved chat. The script prints answer text and
source names, not chat IDs. Type `/summary` for Markdown summary. Type `/quit`
to exit. Keep API keys in an environment or secret manager.

The import package is named `kachex_chat_sdk`. The CLI uses a separate Python
package, so both projects can be installed in one environment without module
conflicts.
