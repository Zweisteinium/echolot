"""The README and the setup guide: every link between them, the repository's files and the app's pages leads somewhere."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
GUIDE = "https://github.com/Zweisteinium/echolot/blob/main/docs/setup.md"


def text(file: Path) -> str:
    return re.sub(r"^```.*?^```", "", file.read_text(), flags=re.M | re.S)


def anchors(file: Path) -> set[str]:
    """The headings' anchors as GitHub makes them."""
    heads = re.findall(r"^#+ (.+)$", text(file), re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}


def test_links_of_the_docs() -> None:
    for page in (ROOT / "README.md", ROOT / "docs" / "setup.md"):
        for link in re.findall(r"\]\((?!https?:)([^)\s]+)\)", text(page)):
            path, _, anchor = link.partition("#")
            target = page.parent / path if path else page
            assert target.is_file(), f"{page.name}: {link}"
            assert not anchor or anchor in anchors(target), f"{page.name}: {link}"


def test_links_into_the_guide() -> None:
    pages = [ROOT / "site" / "index.html", *(ROOT / "src" / "echolot" / "web" / "templates").glob("*.html")]
    found = [a for p in pages for a in re.findall(re.escape(GUIDE) + r"(?:#([\w-]+))?", p.read_text())]
    assert found and {a for a in found if a} <= anchors(ROOT / "docs" / "setup.md")


def test_env_example_is_in_the_guide() -> None:
    """Each variable of deploy/.env.example and the compose files has its place in the guide's table."""
    guide = (ROOT / "docs" / "setup.md").read_text()
    names = set(re.findall(r"^#?([A-Z_]+)=", (ROOT / "deploy" / ".env.example").read_text(), re.M))
    for file in ("compose.yaml", "sense.yaml"):
        names |= set(re.findall(r"\$\{([A-Z_]+)", (ROOT / "deploy" / file).read_text()))
    assert {n for n in names if n not in guide and not n.startswith("VPN_")} == set()


def test_job_defaults_are_the_guides() -> None:
    """The guide's table names each job of the Jobs page that runs by itself, minutes as the schedule has them."""
    from echolot.jobs import schedule

    guide = (ROOT / "docs" / "setup.md").read_text()
    for job in schedule.JOBS:
        if isinstance(job.default, int) and job.name in schedule.TASK_OF:
            every = {60: "every hour"}.get(job.default)
            every = every or (f"every {job.default // 60} h" if job.default > 60 else f"every {job.default} min")
            assert f"| {job.label} | {every} |" in guide, job.label
