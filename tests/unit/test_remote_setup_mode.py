import os
import stat


def test_set_toml_key_keeps_file_permissions(tmp_path):
    from nexus.remote.setup import set_toml_key

    cfg = tmp_path / "config.toml"
    cfg.write_text('[voice.stt]\nengine = "whisper"\n')
    os.chmod(cfg, 0o600)
    set_toml_key(cfg, "voice.stt", "engine", "auto")
    assert 'engine = "auto"' in cfg.read_text()
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600
    set_toml_key(tmp_path / "new.toml", "remote", "enabled", True)   # a new file is private too
    assert stat.S_IMODE((tmp_path / "new.toml").stat().st_mode) == 0o600
