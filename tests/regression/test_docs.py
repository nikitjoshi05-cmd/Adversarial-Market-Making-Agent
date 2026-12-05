"""Guard the submission constraints that are easy to break by editing docs."""
from conftest import ROOT

REQUIRED_SECTIONS = [
    "## 1. Problem Definition", "## 2. Solution Approach", "## 3. User Interface",
    "## 4. System Architecture", "## 5. Invariants", "## 6. Empirical Benchmarks",
    "## 7. Trade-Off Analysis", "## 8. AI Assistance Audit Log",
]


def test_submission_within_800_words_and_complete():
    text = (ROOT / "SUBMISSION.md").read_text(encoding="utf-8")
    assert len(text.split()) <= 800              # same rule as `wc -w`
    for heading in REQUIRED_SECTIONS:
        assert heading in text, heading


def test_mandated_repository_layout():
    for path in ("README.md", "SUBMISSION.md", "Dockerfile", "src", "tests", "requirements.lock"):
        assert (ROOT / path).exists(), path
