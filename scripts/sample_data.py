"""Create a separate local sample database; refuse to overwrite one."""
from pathlib import Path
import database


def main():
    path = Path(__file__).resolve().parents[1] / "sample.db"
    if path.exists():
        raise SystemExit("sample.db already exists; choose another database for new examples")
    database.DATABASE_URL = None
    database.DB_NAME = str(path)
    database.init_db()
    for title, status, slug in [
        ("Sample: article awaiting source review", "Needs Verification", "review"),
        ("Sample: editorially approved briefing", "Approved", "approved"),
        ("Sample: rejected briefing", "Rejected", "rejected"),
    ]:
        database.add_topic(title, f"https://openai.com/sample-{slug}",
                           status=status, summary="Demonstration data only. No research was performed.",
                           evidence="Sample record; no supporting passages recorded.", confidence="low",
                           confidence_reason="Demonstration data.")
    print("Created sample.db with three demonstration records.")


if __name__ == "__main__":
    main()
