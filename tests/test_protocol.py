from boxautomat.protocol import DeviceMessage, DeviceReady, Hit, SwitchState, parse_line


def test_hit_new_protocol():
    assert parse_line("H 512 9340\r\n") == Hit(512, 9340)


def test_hit_without_peak():
    assert parse_line("H 77") == Hit(77, None)


def test_legacy_plain_number():
    assert parse_line("845") == Hit(845)


def test_switch():
    assert parse_line("S1") == SwitchState(True)
    assert parse_line("S0") == SwitchState(False)


def test_ready_and_messages():
    assert parse_line("READY 2.0") == DeviceReady("2.0")
    assert parse_line("ERR MPU6050 nicht gefunden") == DeviceMessage("ERR", "MPU6050 nicht gefunden")


def test_garbage_and_raw_stream_ignored():
    for line in ("", "   ", "R 1234", "H", "H abc", "\x00\xffxx", "hello"):
        assert parse_line(line) is None


def test_example_config_loads_cleanly(caplog):
    from boxautomat.config import PROJECT_DIR, Config, load_config
    cfg = load_config(PROJECT_DIR / "config.example.toml")
    assert not [r for r in caplog.records if r.levelname == "WARNING"]
    assert cfg.display == Config().display and cfg.game == Config().game


def test_sensor_status_aus_firmware_meldungen():
    from boxautomat.protocol import DeviceMessage, sensor_status
    assert sensor_status(DeviceMessage("ERR", "H3LIS331 nicht gefunden")) is False
    assert sensor_status(DeviceMessage("ERR", "H3LIS331 nicht gefunden - Verkabelung SDA=D4 SCL=D5 und 3V3/GND pruefen")) is False
    assert sensor_status(DeviceMessage("ERR", "I2C Lesefehler")) is False
    assert sensor_status(DeviceMessage("INFO", "fw=4.0 sensor=missing range_g=400")) is False
    assert sensor_status(DeviceMessage("INFO", "fw=4.0 sensor=ok range_g=400")) is True
    assert sensor_status(DeviceMessage("INFO", "H3LIS331 gefunden")) is True
    assert sensor_status(DeviceMessage("INFO", "H3LIS331 an Adresse 0x18")) is True
    assert sensor_status(DeviceMessage("INFO", "Schlag ignoriert: Bag ist oben")) is None


def test_sensor_hint_aus_leitungsdiagnose():
    from boxautomat.protocol import DeviceMessage, sensor_hint, sensor_status
    scl = "H3LIS331 nicht gefunden: SDA=ok SCL=masse Leitung_an=D8 - SCL (D5) hat Kurzschluss nach GND"
    assert sensor_status(DeviceMessage("ERR", scl)) is False
    assert sensor_hint(scl) == "SCL AN D5 KURZSCHLUSS NACH GND"
    assert sensor_hint("H3LIS331 nicht gefunden: SDA=ok SCL=offen - ...") == "SCL AN D5 KOMMT NICHT AM SENSOR AN"
    assert sensor_hint("H3LIS331 nicht gefunden: SDA=offen SCL=ok - ...") == "SDA AN D4 KOMMT NICHT AM SENSOR AN"
    assert "SDA UND SCL KOMMEN NICHT AN" in sensor_hint("H3LIS331 nicht gefunden: SDA=offen SCL=offen - ...")
    assert sensor_hint("H3LIS331 nicht gefunden: SDA=ok SCL=ok - beide Leitungen liegen an") == "SENSOR ANTWORTET NICHT"
    assert "WACKELKONTAKT" in sensor_hint("H3LIS331 nicht gefunden: SDA=ok SCL=ok - Sensor antwortet mit falschen Daten")
    assert sensor_hint("H3LIS331 nicht gefunden: SDA=1 SCL=0 - alt") == "SCL AN D5 KOMMT NICHT AM SENSOR AN"   # Firmware 4.1
    assert sensor_hint("H3LIS331 nicht gefunden") == "KABEL AM SENSOR PRUEFEN"
    assert sensor_status(DeviceMessage("INFO", "H3LIS331 an Adresse 0x18, SDA D4 SCL D5, I2C 100 kHz")) is True
