import asyncio
import json
import logging
import os
import sys
from contextlib import AsyncExitStack

import nest_asyncio
from anthropic import Anthropic, APIError
from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

nest_asyncio.apply()

load_dotenv()

MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
MAX_TOKENS = 2024
CONFIG_FILE = "server_config.json"

logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s: %(message)s")
logger = logging.getLogger("mcp_chatbot")


class MCP_ChatBot:
    def __init__(self):
        self.exit_stack = AsyncExitStack()
        self.anthropic = Anthropic()
        # Tools list required for Anthropic API
        self.available_tools = []
        # Prompts list for quick display
        self.available_prompts = []
        # Sessions dict maps tool/prompt names or resource URIs to MCP client sessions
        self.sessions = {}

    async def connect_to_server(self, server_name, server_config):
        try:
            server_params = StdioServerParameters(**server_config)
            stdio_transport = await self.exit_stack.enter_async_context(stdio_client(server_params))
            read, write = stdio_transport
            session = await self.exit_stack.enter_async_context(ClientSession(read, write))
            init = await session.initialize()
            capabilities = init.capabilities

            # Only ask for what the server says it supports
            if capabilities.tools:
                response = await session.list_tools()
                for tool in response.tools:
                    self.sessions[tool.name] = session
                    self.available_tools.append(
                        {
                            "name": tool.name,
                            "description": tool.description,
                            "input_schema": tool.inputSchema,
                        }
                    )

            if capabilities.prompts:
                prompts_response = await session.list_prompts()
                for prompt in prompts_response.prompts:
                    self.sessions[prompt.name] = session
                    self.available_prompts.append(
                        {
                            "name": prompt.name,
                            "description": prompt.description,
                            "arguments": prompt.arguments,
                        }
                    )

            if capabilities.resources:
                resources_response = await session.list_resources()
                for resource in resources_response.resources:
                    self.sessions[str(resource.uri)] = session

        except McpError as e:
            logger.error("MCP error while setting up %s: %s", server_name, e.error.message)
        except Exception as e:  # a server that fails to start must not stop the others
            logger.error("Could not connect to %s: %s", server_name, e)

    async def connect_to_servers(self):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as file:
                data = json.load(file)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            raise SystemExit(f"Cannot read {CONFIG_FILE}: {e}") from e

        for server_name, server_config in data.get("mcpServers", {}).items():
            await self.connect_to_server(server_name, server_config)

    async def process_query(self, query):
        messages = [{"role": "user", "content": query}]

        while True:
            response = self.anthropic.messages.create(
                max_tokens=MAX_TOKENS, model=MODEL, tools=self.available_tools, messages=messages
            )
            messages.append({"role": "assistant", "content": response.content})

            # Answer every tool_use block of this turn in a single user message
            tool_results = []
            for content in response.content:
                if content.type == "text":
                    print(content.text)
                elif content.type == "tool_use":
                    tool_results.append(await self.call_tool(content))

            if not tool_results:
                break
            messages.append({"role": "user", "content": tool_results})

    async def call_tool(self, tool_use):
        """Run one tool call and wrap its output (or its error) as a tool_result block."""
        session = self.sessions.get(tool_use.name)
        if not session:
            text, is_error = f"Tool '{tool_use.name}' not found.", True
        else:
            try:
                result = await session.call_tool(tool_use.name, arguments=tool_use.input)
                text = "\n".join(c.text for c in result.content if c.type == "text")
                is_error = bool(result.isError)
            except McpError as e:
                text, is_error = f"Tool call failed: {e.error.message}", True
        if is_error:
            logger.warning("Tool %s returned an error: %s", tool_use.name, text)
        return {
            "type": "tool_result",
            "tool_use_id": tool_use.id,
            "content": text,
            "is_error": is_error,
        }

    async def get_resource(self, resource_uri):
        session = self.sessions.get(resource_uri)

        # Fallback for papers URIs - try any papers resource session
        if not session and resource_uri.startswith("papers://"):
            for uri, sess in self.sessions.items():
                if uri.startswith("papers://"):
                    session = sess
                    break

        if not session:
            print(f"Resource '{resource_uri}' not found.")
            return

        try:
            result = await session.read_resource(uri=resource_uri)
            if result and result.contents:
                print(f"\nResource: {resource_uri}")
                print("Content:")
                print(result.contents[0].text)
            else:
                print("No content available.")
        except McpError as e:
            print(f"Error: {e.error.message}")

    async def list_prompts(self):
        """List all available prompts."""
        if not self.available_prompts:
            print("No prompts available.")
            return

        print("\nAvailable prompts:")
        for prompt in self.available_prompts:
            print(f"- {prompt['name']}: {prompt['description']}")
            if prompt["arguments"]:
                print("  Arguments:")
                for arg in prompt["arguments"]:
                    arg_name = arg.name if hasattr(arg, "name") else arg.get("name", "")
                    print(f"    - {arg_name}")

    async def execute_prompt(self, prompt_name, args):
        """Execute a prompt with the given arguments."""
        session = self.sessions.get(prompt_name)
        if not session:
            print(f"Prompt '{prompt_name}' not found.")
            return

        try:
            result = await session.get_prompt(prompt_name, arguments=args)
            if result and result.messages:
                prompt_content = result.messages[0].content

                # Extract text from content (handles different formats)
                if isinstance(prompt_content, str):
                    text = prompt_content
                elif hasattr(prompt_content, "text"):
                    text = prompt_content.text
                else:
                    # Handle list of content items
                    text = " ".join(
                        item.text if hasattr(item, "text") else str(item) for item in prompt_content
                    )

                print(f"\nExecuting prompt '{prompt_name}'...")
                await self.process_query(text)
        except McpError as e:
            print(f"Error: {e.error.message}")

    async def chat_loop(self):
        print("\nMCP Chatbot Started!")
        print("Type your queries or 'quit' to exit.")
        print("Use @folders to see available topics")
        print("Use @<topic> to search papers in that topic")
        print("Use /prompts to list available prompts")
        print("Use /prompt <name> <arg1=value1> to execute a prompt")

        while True:
            try:
                query = input("\nQuery: ").strip()
                if not query:
                    continue

                if query.lower() == "quit":
                    break

                # Check for @resource syntax first
                if query.startswith("@"):
                    # Remove @ sign
                    topic = query[1:]
                    if topic == "folders":
                        resource_uri = "papers://folders"
                    else:
                        resource_uri = f"papers://{topic}"
                    await self.get_resource(resource_uri)
                    continue

                # Check for /command syntax
                if query.startswith("/"):
                    parts = query.split()
                    command = parts[0].lower()

                    if command == "/prompts":
                        await self.list_prompts()
                    elif command == "/prompt":
                        if len(parts) < 2:
                            print("Usage: /prompt <name> <arg1=value1> <arg2=value2>")
                            continue

                        prompt_name = parts[1]
                        args = {}

                        # Parse arguments
                        for arg in parts[2:]:
                            if "=" in arg:
                                key, value = arg.split("=", 1)
                                args[key] = value

                        await self.execute_prompt(prompt_name, args)
                    else:
                        print(f"Unknown command: {command}")
                    continue

                await self.process_query(query)

            except APIError as e:
                print(f"\nClaude API error: {e}")
            except McpError as e:
                print(f"\nMCP error: {e.error.message}")
            except (KeyboardInterrupt, EOFError):
                break

    async def cleanup(self):
        await self.exit_stack.aclose()


async def main():
    chatbot = MCP_ChatBot()
    try:
        await chatbot.connect_to_servers()
        await chatbot.chat_loop()
    finally:
        await chatbot.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
