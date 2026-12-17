from core.minecraft_process import is_minecraft_client_process


def test_detects_vanilla_client_javaw_process():
    command = [
        r"C:\Program Files\Java\bin\javaw.exe",
        "-Xmx8G", "-cp", "libraries/*", "net.minecraft.client.main.Main",
        "--username", "Player", "--uuid", "1234", "--gameDir", r"D:\FiercyLauncher",
    ]
    assert is_minecraft_client_process("javaw.exe", command)


def test_detects_neoforge_client_bootstrap():
    command = [
        "javaw.exe", "-cp", "libraries/*",
        "cpw.mods.bootstraplauncher.BootstrapLauncher",
        "--launchTarget", "neoforgeclient", "--gameDir", r"D:\FiercyLauncher\instances\FiercyZombi",
    ]
    assert is_minecraft_client_process("javaw.exe", command)


def test_ignores_java_server_and_non_java_processes():
    assert not is_minecraft_client_process("java.exe", ["java.exe", "-jar", "server.jar", "--nogui"])
    assert not is_minecraft_client_process("python.exe", ["python.exe", "net.minecraft.client.main.Main"])


def test_ignores_unrelated_java_process():
    assert not is_minecraft_client_process("javaw.exe", ["javaw.exe", "-jar", "other-app.jar"])
