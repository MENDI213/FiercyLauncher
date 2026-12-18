from core.crash_diagnostics import analyze_minecraft_failure


def test_diagnose_early_java_crash_without_crash_report(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "fiercy-console-latest.log").write_text(
        "UnsupportedClassVersionError: class file version 65.0, runtime recognizes up to 61.0\n",
        encoding="utf-8",
    )
    result = analyze_minecraft_failure(tmp_path)
    assert result["key"] == "java"
    assert "Java" in result["title"]
    assert "Консоль запуска" in result["copy_text"]


def test_diagnose_memory_error_and_redact_tokens(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "latest.log").write_text(
        "OutOfMemoryError: Java heap space\naccess_token=secret-value\n",
        encoding="utf-8",
    )
    result = analyze_minecraft_failure(tmp_path)
    assert result["key"] == "memory"
    assert "secret-value" not in result["copy_text"]


def test_diagnose_unknown_early_exit_without_crash_report(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "fiercy-console-latest.log").write_text("Starting launcher JVM\n", encoding="utf-8")
    result = analyze_minecraft_failure(tmp_path)
    assert result["key"] == "early_exit"
    assert "до создания crash-report" in result["title"]


def test_redacts_camel_case_tokens_and_command_line_arguments(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "fiercy-console-latest.log").write_text(
        '"accessToken": "camel-secret" --accessToken another-secret\n', encoding="utf-8"
    )
    result = analyze_minecraft_failure(tmp_path)
    assert "camel-secret" not in result["copy_text"]
    assert "another-secret" not in result["copy_text"]


def test_diagnose_native_jvm_crash_without_minecraft_crash_report(tmp_path):
    (tmp_path / "hs_err_pid1234.log").write_text(
        "A fatal error has been detected by the Java Runtime Environment\nSIGSEGV\nProblematic frame:",
        encoding="utf-8",
    )
    result = analyze_minecraft_failure(tmp_path)
    assert result["key"] == "native_crash"
    assert result["jvm_error_path"].endswith("hs_err_pid1234.log")


def test_ignores_old_log_from_a_previous_launch(tmp_path):
    import os
    import time
    logs = tmp_path / "logs"
    logs.mkdir()
    stale = logs / "latest.log"
    stale.write_text("OutOfMemoryError: Java heap space\n", encoding="utf-8")
    old = time.time() - 3600
    os.utime(stale, (old, old))
    result = analyze_minecraft_failure(tmp_path, since_timestamp=time.time())
    assert result["key"] == "no_logs"
