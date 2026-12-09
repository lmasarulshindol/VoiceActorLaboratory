"""Store 版 Python ではマイクが開かないため、起動時に切り替える。"""

import main as app_main


def test_store_python_is_detected():
    store = (
        r"C:\Program Files\WindowsApps"
        r"\PythonSoftwareFoundation.Python.3.13_3.13.3824.0_x64__qbz5n2kfra8p0"
        r"\pythonw.exe"
    )
    local = r"C:\Users\lmasa\AppData\Local\Programs\Python\Python310\pythonw.exe"
    assert app_main.is_store_python(store) is True
    assert app_main.is_store_python(local) is False


def test_local_python310_is_windowless(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    root = tmp_path / "Programs" / "Python" / "Python310"
    root.mkdir(parents=True)
    assert app_main.local_python310() is None
    console = root / "python.exe"
    console.touch()
    assert app_main.local_python310() == console
    windowless = root / "pythonw.exe"
    windowless.touch()
    assert app_main.local_python310() == windowless
