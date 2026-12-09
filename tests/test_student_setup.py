import asyncio
import json

import pytest

from synyp.auth import derive_keys
from synyp_agent import setup


def test_config_holds_key_not_password(tmp_path):
    path = tmp_path / "config.json"
    setup.write_config(str(path), "  Информатика 1 ", "құпиясөз1", student="Oqushy")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    k = derive_keys("құпиясөз1", "Информатика 1")
    assert cfg == {"room_name": "Информатика 1", "room": "1", "port": 8090, "hub": "", "tls": True,
                   "token": k["token"], "hub_pub": k["hub_pub"], "student": "Oqushy"}
    assert "құпиясөз1" not in path.read_text(encoding="utf-8")


def test_config_rejects_bad_input(tmp_path):
    with pytest.raises(ValueError):
        setup.write_config(str(tmp_path / "c.json"), "", "құпиясөз1")
    with pytest.raises(ValueError):
        setup.write_config(str(tmp_path / "c.json"), "Каб", "123")


def test_install_plan_with_student_account():
    steps = setup.install_plan(r"C:\Program Files\Synyp", student="Oqushy")
    names = [s[0] for s in steps]
    assert names == ["firewall", "account", "autologon", "task_sys", "task_user", "start_sys"]
    user_xml = dict((s[0], s) for s in steps)["task_user"][1]
    assert "Oqushy" in user_xml and "synyp_user.exe" in user_xml and "LogonTrigger" in user_xml
    sys_xml = dict((s[0], s) for s in steps)["task_sys"][1]
    assert "S-1-5-18" in sys_xml and "synyp_sys.exe" in sys_xml and "BootTrigger" in sys_xml


def test_install_plan_without_student_account_runs_for_any_user():
    steps = setup.install_plan(r"C:\Program Files\Synyp", student="")
    names = [s[0] for s in steps]
    assert "account" not in names and "autologon" not in names
    user_xml = dict((s[0], s) for s in steps)["task_user"][1]
    assert "S-1-5-32-545" in user_xml  # «Пайдаланушылар» тобы — кім кірсе де


def test_parse_args():
    a = setup.parse_args(["--room", "Каб 1", "--password", "құпиясөз1", "--student-account"])
    assert a.room == "Каб 1" and a.password == "құпиясөз1" and a.student_account and not a.uninstall
    assert setup.parse_args(["--uninstall"]).uninstall


async def test_sys_agent_guards_student_account():
    from synyp_agent.sys_agent import SysAgent
    calls = []
    agent = SysAgent(hosts_path="unused", run=lambda a: None)
    task = asyncio.create_task(agent.guard_student("Oqushy", every=0.05, apply=lambda u: calls.append(u)))
    await asyncio.sleep(0.18)
    task.cancel()
    assert len(calls) >= 2 and set(calls) == {"Oqushy"}


def test_student_policy_values():
    from synyp_agent.sys_agent import STUDENT_POLICIES
    names = {n for _, n, _ in STUDENT_POLICIES}
    assert {"DisableTaskMgr", "DisableRegistryTools"} <= names
    assert all(v == 1 for _, _, v in STUDENT_POLICIES)
