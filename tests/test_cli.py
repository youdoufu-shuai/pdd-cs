# -*- coding: utf-8 -*-
"""CLI 命令端到端测试（子进程运行真实命令）。"""
from __future__ import annotations

import json
import socket
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _make_config(tmp_path: Path) -> Path:
    """基于示例配置生成一份测试配置（数据目录指向临时目录）。"""
    text = (ROOT / "config" / "config.example.yaml").read_text(encoding="utf-8")
    text = text.replace("data_dir: data", f"data_dir: {tmp_path.as_posix()}")
    text = text.replace("config/secrets/cookies.json", (tmp_path / "missing-cookie.json").as_posix())
    config = tmp_path / "config.yaml"
    config.write_text(text, encoding="utf-8")
    return config


def _run(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if args and args[0] != "demo":
        env = {key: value for key, value in env.items() if not key.startswith("PDD_CS_")}
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "pdd_cs", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )


def test_cli_version():
    result = _run(["version"])
    assert result.returncode == 0
    assert "pdd-cs" in result.stdout


def test_cli_simulate(tmp_path):
    config = _make_config(tmp_path)
    result = _run(["simulate", "什么时候发货？", "我要退货", "--config", str(config)])
    assert result.returncode == 0, result.stderr
    assert "关键词" in result.stdout or "keyword" in result.stdout
    assert "转人工" in result.stdout or "transfer" in result.stdout
    assert "首轮回复预览" in result.stdout


def test_cli_stats(tmp_path):
    config = _make_config(tmp_path)
    result = _run(["stats", "--config", str(config)])
    assert result.returncode == 0, result.stderr
    assert "今日统计" in result.stdout


def test_cli_export(tmp_path):
    config = _make_config(tmp_path)
    target = tmp_path / "export.json"
    result = _run(["export", "--config", str(config), "--output", str(target)])
    assert result.returncode == 0, result.stderr
    assert target.exists()
    data = json.loads(target.read_text(encoding="utf-8"))
    assert "messages" in data and "conversations" in data and "replies" in data


def test_cli_doctor(tmp_path):
    config = _make_config(tmp_path)
    result = _run(["doctor", "--config", str(config)])
    # 没有真实 Cookie 时 doctor 返回 1，但自检流程必须完整跑完
    assert result.returncode in (0, 1)
    assert "环境自检" in result.stdout
    assert "Cookie" in result.stdout
    assert "规则" in result.stdout


def test_cli_doctor_offline_does_not_construct_platform_client(tmp_path, monkeypatch, capsys):
    from argparse import Namespace
    from pdd_cs import __main__ as cli
    from pdd_cs.config import Config
    from pdd_cs.pdd.auth import CookieStore

    cfg = Config.load(_make_config(tmp_path), root=tmp_path)
    cfg.pdd.cookie_file = tmp_path / "mock-cookies.json"
    CookieStore(cfg.pdd.cookie_file).save_text("PASS_ID=synthetic-test")
    monkeypatch.setattr(cli, "_load_config", lambda _args: cfg)

    def unexpected_network(*_args, **_kwargs):
        raise AssertionError("offline doctor must not create a platform client")

    monkeypatch.setattr(cli, "PDDClient", unexpected_network)
    cli.cmd_doctor(Namespace(offline=True))
    assert "离线模式：未请求平台接口" in capsys.readouterr().out


def test_cli_lint(tmp_path):
    config = _make_config(tmp_path)
    result = _run(["lint", "--config", str(config)])
    assert result.returncode == 0, result.stderr
    assert "合规体检" in result.stdout


def test_cli_qc(tmp_path):
    config = _make_config(tmp_path)
    result = _run(["qc", "--days", "3", "--config", str(config)])
    assert result.returncode == 0, result.stderr
    assert "会话质检" in result.stdout


def test_cli_rules_export_import(tmp_path):
    import shutil

    from pdd_cs.config import PROJECT_ROOT

    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    for name in ("keywords.yaml", "transfer.yaml", "replace.yaml"):
        shutil.copyfile(PROJECT_ROOT / "config" / "rules" / name, rules_dir / name)
    text = (PROJECT_ROOT / "config" / "config.example.yaml").read_text(encoding="utf-8")
    text = text.replace("data_dir: data", f"data_dir: {(tmp_path / 'data').as_posix()}")
    for name in ("keywords.yaml", "transfer.yaml", "replace.yaml"):
        text = text.replace(f"config/rules/{name}", str(rules_dir / name))
    config = tmp_path / "rules-config.yaml"
    config.write_text(text, encoding="utf-8")

    csv_path = tmp_path / "keywords.csv"
    result = _run(["rules", "export", "--type", "keywords", "--output", str(csv_path), "--config", str(config)])
    assert result.returncode == 0, result.stderr
    assert csv_path.exists()

    result = _run(["rules", "import", "--type", "keywords", "--input", str(csv_path), "--config", str(config)])
    assert result.returncode == 0, result.stderr
    assert "导入完成" in result.stdout


def test_cli_alert_test_disabled(tmp_path):
    config = _make_config(tmp_path)
    result = _run(["alert-test", "--config", str(config)])
    assert result.returncode == 1
    assert "未启用" in result.stdout or "未配置" in result.stdout


def test_isolated_demo_does_not_use_business_config(tmp_path, monkeypatch):
    source = tmp_path / "broken.yaml"
    source.write_text("invalid: [", encoding="utf-8")
    monkeypatch.setenv("PDD_CS_CONFIG", str(source))
    monkeypatch.setenv("PDD_CS_DATA_DIR", str(tmp_path / "production"))
    monkeypatch.setenv("PDD_CS_HOST", "0.0.0.0")
    monkeypatch.setenv("PDD_CS_AUTH_TOKEN", "synthetic-secret-for-demo-test")
    result = _run(["demo", "--port", "0", "--no-browser", "--seconds", "1"])
    assert result.returncode == 0, result.stderr
    assert "http://127.0.0.1:" in result.stdout and "演示已结束" in result.stdout
    assert "synthetic-secret" not in result.stdout
    assert not (tmp_path / "production").exists()
    assert source.read_text(encoding="utf-8") == "invalid: ["
    assert _run(["demo", "--seconds", "-1"]).returncode == 2

def test_second_process_cannot_start_a_worker_in_the_same_directory(tmp_path):
    from pdd_cs.run_lock import exclusive_run

    config = _make_config(tmp_path)
    args = ["run", "--config", str(config), "--no-dashboard"]
    with exclusive_run(tmp_path):
        blocked = _run(args, timeout=12)
        assert blocked.returncode == 1 and "已有接待进程" in blocked.stdout
        assert not (tmp_path / "pdd_cs.db").exists()
    # 锁文件仍然存在，原进程退出后应能正常获取；无面板且无登录态时应明确退出。
    assert (tmp_path / ".pdd-cs.lock").exists()
    unlocked = _run(args, timeout=12)
    assert unlocked.returncode == 1 and "所有店铺均启动失败" in unlocked.stdout
    assert "已有接待进程" not in unlocked.stdout


def test_busy_dashboard_port_stops_before_any_shop_is_started(tmp_path):
    config = _make_config(tmp_path)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        result = _run(["run", "--port", str(busy.getsockname()[1]), "--config", str(config)], timeout=12)
    assert result.returncode == 1
    assert "尚未连接店铺" in result.stdout and "无法启动面板" in result.stdout
    assert "所有店铺均启动失败" not in result.stdout
    assert "尚未登录" not in result.stdout

def test_simulation_rejects_disabled_shop_with_clear_message(tmp_path):
    cfg = _make_config(tmp_path)
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(
        "shops: []", "shops: [{id: closed, enabled: false}]"), encoding="utf-8")
    result = _run(["simulate", "发货时间", "--config", str(cfg), "--shop", "closed"])
    assert result.returncode == 2 and "启用状态" in result.stdout
    assert "Traceback" not in result.stderr
