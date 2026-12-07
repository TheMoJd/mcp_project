"""Tests for research_server.py. arXiv is mocked: no network access."""

import json
from datetime import datetime
from types import SimpleNamespace

import arxiv
import pytest

import research_server as rs


def fake_paper(short_id: str, title: str) -> SimpleNamespace:
    return SimpleNamespace(
        get_short_id=lambda: short_id,
        title=title,
        authors=[SimpleNamespace(name="Ada Lovelace"), SimpleNamespace(name="Alan Turing")],
        summary=f"Summary of {title}.",
        pdf_url=f"https://arxiv.org/pdf/{short_id}",
        published=datetime(2025, 1, 15),
    )


class FakeClient:
    papers: list = []
    error: Exception | None = None
    last_search = None

    def results(self, search):
        FakeClient.last_search = search
        if FakeClient.error:
            raise FakeClient.error
        return iter(FakeClient.papers)


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "PAPER_DIR", str(tmp_path / "papers"))
    monkeypatch.setattr(rs.arxiv, "Client", FakeClient)
    FakeClient.papers = [
        fake_paper("2501.00001v1", "Paper A"),
        fake_paper("2501.00002v1", "Paper B"),
    ]
    FakeClient.error = None
    return tmp_path / "papers"


def test_search_papers_returns_ids_and_saves_them(isolated_store):
    ids = rs.search_papers("Large Language Models", max_results=2)

    assert ids == ["2501.00001v1", "2501.00002v1"]
    saved = json.loads((isolated_store / "large_language_models" / "papers_info.json").read_text())
    assert saved["2501.00001v1"] == {
        "title": "Paper A",
        "authors": ["Ada Lovelace", "Alan Turing"],
        "summary": "Summary of Paper A.",
        "pdf_url": "https://arxiv.org/pdf/2501.00001v1",
        "published": "2025-01-15",
    }


def test_search_papers_merges_with_existing_results(isolated_store):
    rs.search_papers("llm")
    FakeClient.papers = [fake_paper("2501.00003v1", "Paper C")]
    rs.search_papers("llm")

    saved = json.loads((isolated_store / "llm" / "papers_info.json").read_text())
    assert set(saved) == {"2501.00001v1", "2501.00002v1", "2501.00003v1"}


def test_search_papers_clamps_max_results():
    rs.search_papers("llm", max_results=10_000)
    assert FakeClient.last_search.max_results == rs.MAX_RESULTS_LIMIT


def test_search_papers_cannot_escape_the_store(isolated_store, tmp_path):
    rs.search_papers("../../etc")

    assert (isolated_store / "etc" / "papers_info.json").is_file()
    assert not (tmp_path.parent / "etc").exists()


def test_search_papers_reports_arxiv_errors(isolated_store):
    FakeClient.error = arxiv.ArxivError("https://export.arxiv.org", 0, "boom")

    with pytest.raises(RuntimeError, match="arXiv search failed"):
        rs.search_papers("llm")
    assert not isolated_store.exists()


def test_search_papers_does_not_write_to_stdout(capsys):
    rs.search_papers("llm")
    assert capsys.readouterr().out == ""


def test_extract_info_finds_a_saved_paper():
    rs.search_papers("llm")
    info = json.loads(rs.extract_info("2501.00002v1"))
    assert info["title"] == "Paper B"


def test_extract_info_handles_unknown_paper_and_empty_store():
    assert "no saved information" in rs.extract_info("9999.99999")


def test_extract_info_skips_corrupted_files(isolated_store):
    rs.search_papers("llm")
    bad = isolated_store / "broken"
    bad.mkdir()
    (bad / "papers_info.json").write_text("{not json")

    assert json.loads(rs.extract_info("2501.00001v1"))["title"] == "Paper A"


def test_folders_resource_lists_topics():
    assert "No topics found." in rs.get_available_folders()
    rs.search_papers("llm")
    rs.search_papers("education")

    content = rs.get_available_folders()
    assert "- education\n" in content
    assert "- llm\n" in content


def test_topic_resource_renders_markdown():
    rs.search_papers("large language models")
    content = rs.get_topic_papers("large_language_models")

    assert "Total papers: 2" in content
    assert "## Paper A" in content
    assert "Ada Lovelace, Alan Turing" in content


def test_topic_resource_for_unknown_topic():
    assert "No papers found" in rs.get_topic_papers("quantum")


@pytest.mark.parametrize("topic", ["", "   ", "../.."])
def test_topic_slug_rejects_empty_topics(topic):
    with pytest.raises(ValueError):
        rs.topic_slug(topic)


def test_search_prompt_mentions_topic_and_count():
    prompt = rs.generate_search_prompt("graph neural networks", num_papers=3)
    assert "search_papers(topic='graph neural networks', max_results=3)" in prompt
