import pytest

from agents.terraform_generator import tools


@pytest.fixture(autouse=True)
def tmp_output(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "OUTPUT_DIR", str(tmp_path))
    return tmp_path


def test_write_ok(tmp_output):
    r = tools.write_terraform_files("demo-1", {"main.tf": "# x\n", "README.md": "hi"})
    assert r["status"] == "ok" and r["written"] == ["README.md", "main.tf"]
    assert (tmp_output / "demo-1" / "main.tf").read_text() == "# x\n"


@pytest.mark.parametrize("name", ["../evil.tf", "a/b.tf", "..\\x.tf", "script.sh", "main.py"])
def test_rejects_bad_names(name):
    assert tools.write_terraform_files("demo", {name: "x"})["status"] == "error"


@pytest.mark.parametrize("run_id", ["../x", "a/b", "", "x" * 65])
def test_rejects_bad_run_id(run_id):
    assert tools.write_terraform_files(run_id, {"main.tf": ""})["status"] == "error"
    assert tools.validate_terraform(run_id)["status"] == "error"


def test_validate_missing_run():
    assert tools.validate_terraform("nope")["status"] == "error"


def test_validate_skipped_without_terraform(monkeypatch):
    tools.write_terraform_files("d", {"main.tf": ""})
    monkeypatch.setattr(tools.shutil, "which", lambda _: None)
    assert tools.validate_terraform("d")["status"] == "skipped"


def test_used_run_id_is_refused_and_redesign_clears_old_plan(tmp_path, monkeypatch):
    from agents.terraform_generator import tools as gt
    monkeypatch.setattr(gt, "OUTPUT_DIR", str(tmp_path))
    d = tmp_path / "r9"
    d.mkdir()
    (d / "old.tf").write_text("# old")
    (d / "APPROVAL.json").write_text("{}")
    assert gt.write_terraform_files("r9", {"main.tf": "# new"})["status"] == "ok"
    assert not (d / "old.tf").exists() and not (d / "APPROVAL.json").exists()
    (d / "APPLY_FAILED.json").write_text("{}")
    r = gt.write_terraform_files("r9", {"main.tf": "# again"})
    assert r["status"] == "error" and "r9-2" in r["error"]
