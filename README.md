# MCP Research Chatbot

[![CI](https://github.com/TheMoJd/mcp_project/actions/workflows/ci.yml/badge.svg)](https://github.com/TheMoJd/mcp_project/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A terminal research assistant where **Claude acts as an MCP client**. It connects to a custom
MCP server that searches arXiv and keeps a local paper library, plus the official `filesystem`
and `fetch` reference servers, and decides on its own which tool to call.

## Example session

The commands (`@folders`, `@<topic>`, `/prompts`, `/prompt`) are handled locally by the client;
anything else is sent to Claude, which calls MCP tools as needed. Abridged, illustrative output:

```text
$ uv run mcp_chatbot.py

MCP Chatbot Started!
Type your queries or 'quit' to exit.

Query: Find 2 recent papers on retrieval-augmented generation and save the key points to notes.md
I'll search arXiv first.
I found two papers. Let me pull their details.
...
I've written a summary of both papers to notes.md in the workspace folder.

Query: @folders
# Available Topics

- retrieval_augmented_generation

Query: /prompts
Available prompts:
- generate_search_prompt: Generate a prompt for Claude to find and discuss academic papers on a specific topic.
  Arguments:
    - topic
    - num_papers

Query: /prompt generate_search_prompt topic=diffusion_models num_papers=3
Executing prompt 'generate_search_prompt'...
```

## Architecture

```mermaid
flowchart LR
    U[User in terminal] --> C["mcp_chatbot.py<br/>(MCP client + agent loop)"]
    C <-->|Messages API + tool use| A[Claude]
    C <-->|stdio| R["research_server.py<br/>(FastMCP)"]
    C <-->|stdio| F["filesystem server<br/>(./workspace only)"]
    C <-->|stdio| W[fetch server]
    R <-->|search| X[(arXiv API)]
    R <--> P[("papers/&lt;topic&gt;/papers_info.json")]
```

- **`mcp_chatbot.py`** starts every server listed in `server_config.json`, collects their tools,
  prompts and resources, and runs the tool-use loop with Claude until it stops asking for tools.
- **`research_server.py`** is the custom MCP server:

  | Kind | Name | What it does |
  |---|---|---|
  | Tool | `search_papers(topic, max_results=5)` | Searches arXiv, stores metadata under `papers/<topic>/` |
  | Tool | `extract_info(paper_id)` | Returns the stored metadata of one paper |
  | Resource | `papers://folders` | Lists the topics already searched |
  | Resource | `papers://{topic}` | Markdown digest of the papers of a topic |
  | Prompt | `generate_search_prompt(topic, num_papers)` | Ready-made "search and synthesise" instruction |

- **`filesystem`** ([`@modelcontextprotocol/server-filesystem`](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem))
  is restricted to `./workspace`, so Claude can write notes there but cannot read `.env` or the source.
- **`fetch`** ([`mcp-server-fetch`](https://github.com/modelcontextprotocol/servers/tree/main/src/fetch))
  lets Claude read a web page, e.g. a paper's abstract page.

## Installation

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), and Node.js (`npx`) for the
filesystem server.

```bash
git clone git@github.com:TheMoJd/mcp_project.git
cd mcp_project
uv sync
cp .env.example .env   # then set ANTHROPIC_API_KEY
```

## Configuration

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | yes | | Claude API key |
| `ANTHROPIC_MODEL` | no | `claude-sonnet-5-5` | Model used by the chatbot |

Servers are declared in `server_config.json` with the same `mcpServers` format as Claude Desktop.
Add or remove an entry to change what Claude can use; paths are relative to the directory you
launch the chatbot from.

## Usage

```bash
uv run mcp_chatbot.py
```

| Input | Effect |
|---|---|
| any text | Sent to Claude, which may call tools |
| `@folders` | Lists saved topics |
| `@<topic>` | Shows the saved papers of a topic |
| `/prompts` | Lists the prompts exposed by the servers |
| `/prompt <name> key=value ...` | Runs a prompt through Claude |
| `quit` | Exits |

The research server can also be used on its own by any MCP host (Claude Desktop, MCP Inspector):

```bash
npx @modelcontextprotocol/inspector uv run research_server.py
```

## Development

```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest
```

Tests cover the research server with arXiv mocked, so they need neither network access nor an
API key. CI runs lint, format check and tests on every push and pull request.

## Limitations

- Each query starts a fresh conversation: Claude has no memory of earlier turns.
- Only stdio transport; no streaming of Claude's answers.
- The paper library is plain JSON files, with no locking and no full-text PDF indexing.
- `fetch` can reach any URL, so treat pages it reads as untrusted input.

## Context

Built while following the DeepLearning.AI short course
[*MCP: Build Rich-Context AI Apps with Anthropic*](https://www.deeplearning.ai/short-courses/mcp-build-rich-context-ai-apps-with-anthropic/).
The client and the research server start from the course code; this repository adds the
configurable model, a sandboxed filesystem server, stricter error handling, tests and CI.

## License

[MIT](LICENSE)
