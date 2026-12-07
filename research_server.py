"""MCP server that searches arXiv and keeps the results in a local JSON store.

Exposes two tools (`search_papers`, `extract_info`), two resources
(`papers://folders`, `papers://{topic}`) and one prompt (`generate_search_prompt`).
It speaks MCP over stdio, so stdout is reserved for the protocol: logs go to stderr.
"""

import json
import logging
import os
import re
import sys

import arxiv
from mcp.server.fastmcp import FastMCP

PAPER_DIR = "papers"
MAX_RESULTS_LIMIT = 50

logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("research_server")

mcp = FastMCP("research")


def topic_slug(topic: str) -> str:
    """Turn a free-text topic into a safe folder name (no path separators, no dots)."""
    slug = re.sub(r"[^a-z0-9]+", "_", topic.lower()).strip("_")
    if not slug:
        raise ValueError(f"Invalid topic: {topic!r}")
    return slug


def _load_papers(file_path: str) -> dict:
    try:
        with open(file_path, encoding="utf-8") as json_file:
            return json.load(json_file)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        logger.warning("Corrupted papers file ignored: %s", file_path)
        return {}


@mcp.tool()
def search_papers(topic: str, max_results: int = 5) -> list[str]:
    """
    Search for papers on arXiv based on a topic and store their information.

    Args:
        topic: The topic to search for
        max_results: Maximum number of results to retrieve (default: 5, max: 50)

    Returns:
        List of paper IDs found in the search
    """
    max_results = max(1, min(max_results, MAX_RESULTS_LIMIT))
    path = os.path.join(PAPER_DIR, topic_slug(topic))

    search = arxiv.Search(
        query=topic,
        max_results=max_results,
        sort_by=arxiv.SortCriterion.Relevance,
    )
    try:
        papers = list(arxiv.Client().results(search))
    except arxiv.ArxivError as exc:
        logger.error("arXiv search failed for %r: %s", topic, exc)
        raise RuntimeError(f"arXiv search failed: {exc}") from exc

    os.makedirs(path, exist_ok=True)
    file_path = os.path.join(path, "papers_info.json")
    papers_info = _load_papers(file_path)

    paper_ids = []
    for paper in papers:
        paper_id = paper.get_short_id()
        paper_ids.append(paper_id)
        papers_info[paper_id] = {
            "title": paper.title,
            "authors": [author.name for author in paper.authors],
            "summary": paper.summary,
            "pdf_url": paper.pdf_url,
            "published": str(paper.published.date()),
        }

    with open(file_path, "w", encoding="utf-8") as json_file:
        json.dump(papers_info, json_file, indent=2)

    logger.info("Saved %d papers for %r in %s", len(paper_ids), topic, file_path)
    return paper_ids


@mcp.tool()
def extract_info(paper_id: str) -> str:
    """
    Search for information about a specific paper across all topic directories.

    Args:
        paper_id: The ID of the paper to look for

    Returns:
        JSON string with paper information if found, error message if not found
    """
    if os.path.isdir(PAPER_DIR):
        for item in sorted(os.listdir(PAPER_DIR)):
            file_path = os.path.join(PAPER_DIR, item, "papers_info.json")
            if os.path.isfile(file_path):
                papers_info = _load_papers(file_path)
                if paper_id in papers_info:
                    return json.dumps(papers_info[paper_id], indent=2)

    return f"There's no saved information related to paper {paper_id}."


@mcp.resource("papers://folders")
def get_available_folders() -> str:
    """
    List all available topic folders in the papers directory.

    This resource provides a simple list of all available topic folders.
    """
    folders = []
    if os.path.isdir(PAPER_DIR):
        for topic_dir in sorted(os.listdir(PAPER_DIR)):
            if os.path.isfile(os.path.join(PAPER_DIR, topic_dir, "papers_info.json")):
                folders.append(topic_dir)

    content = "# Available Topics\n\n"
    if folders:
        content += "".join(f"- {folder}\n" for folder in folders)
        content += f"\nUse @{folders[0]} to access papers in that topic.\n"
    else:
        content += "No topics found.\n"
    return content


@mcp.resource("papers://{topic}")
def get_topic_papers(topic: str) -> str:
    """
    Get detailed information about papers on a specific topic.

    Args:
        topic: The research topic to retrieve papers for
    """
    papers_file = os.path.join(PAPER_DIR, topic_slug(topic), "papers_info.json")
    if not os.path.isfile(papers_file):
        return (
            f"# No papers found for topic: {topic}\n\nTry searching for papers on this topic first."
        )

    try:
        with open(papers_file, encoding="utf-8") as f:
            papers_data = json.load(f)
    except json.JSONDecodeError:
        return f"# Error reading papers data for {topic}\n\nThe papers data file is corrupted."

    content = f"# Papers on {topic.replace('_', ' ').title()}\n\n"
    content += f"Total papers: {len(papers_data)}\n\n"
    for paper_id, paper_info in papers_data.items():
        content += f"## {paper_info.get('title', 'Untitled')}\n"
        content += f"- **Paper ID**: {paper_id}\n"
        content += f"- **Authors**: {', '.join(paper_info.get('authors', []))}\n"
        content += f"- **Published**: {paper_info.get('published', 'unknown')}\n"
        pdf_url = paper_info.get("pdf_url", "")
        content += f"- **PDF URL**: [{pdf_url}]({pdf_url})\n\n"
        content += f"### Summary\n{paper_info.get('summary', '')[:500]}...\n\n"
        content += "---\n\n"
    return content


@mcp.prompt()
def generate_search_prompt(topic: str, num_papers: int = 5) -> str:
    """Generate a prompt for Claude to find and discuss academic papers on a specific topic."""
    return f"""Search for {num_papers} academic papers about '{topic}' using the search_papers tool. Follow these instructions:
    1. First, search for papers using search_papers(topic='{topic}', max_results={num_papers})
    2. For each paper found, extract and organize the following information:
       - Paper title
       - Authors
       - Publication date
       - Brief summary of the key findings
       - Main contributions or innovations
       - Methodologies used
       - Relevance to the topic '{topic}'

    3. Provide a comprehensive summary that includes:
       - Overview of the current state of research in '{topic}'
       - Common themes and trends across the papers
       - Key research gaps or areas for future investigation
       - Most impactful or influential papers in this area

    4. Organize your findings in a clear, structured format with headings and bullet points for easy readability.

    Please present both detailed information about each paper and a high-level synthesis of the research landscape in {topic}."""  # noqa: E501


if __name__ == "__main__":
    mcp.run(transport="stdio")
