from pathlib import Path
import runpy

api = runpy.run_path(str(Path(__file__).parents[1] / "skills/paper-download/examples/scheduler.py"))


def test_issue_resume(tmp_path):
    rows = [dict(index=str(i), IEEE=f"https://ieeexplore.ieee.org/document/{i}",
                 title=f"Paper {i}", status="missing") for i in range(1, 18)]
    rows[0]["status"] = "verified"
    temp = tmp_path / "Paper_2.pdf.fdmdownload"
    temp.write_bytes(b"x")
    now = temp.stat().st_mtime
    active, stale = api["transfers"](rows, tmp_path, now)
    assert active == {"2"} and not stale
    assert api["transfers"](rows, tmp_path, now + 181) == (set(), {"2"})
    slots = ["-"] + [str(i) for i in range(1, 17)]
    plan = api["schedule"](rows, slots, active, stale, 15, missed=["3"])
    assert plan["batches"] == [[1, list(range(5, 15))]]
    assert plan["waiting"] == ["2"] and plan["review"] == ["17"]
    assert plan["singles"] == [[1, 4], [1, 15], [2, 1], [2, 2]]
    paused = api["schedule"](rows, slots, active, stale, denied=True)
    assert not paused["singles"] and not paused["batches"]

def test_windows_progress_retry(tmp_path, monkeypatch):
    run = runpy.run_path(str(Path(__file__).parents[1] / "skills/paper-download/examples/run.py"))
    replace = Path.replace
    attempts = []

    def locked_once(path, target):
        attempts.append(path)
        if len(attempts) == 1:
            raise PermissionError
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", locked_once)
    target = tmp_path / "status.json"
    run["write"](target, b"{}")
    assert target.read_bytes() == b"{}" and len(attempts) == 2
