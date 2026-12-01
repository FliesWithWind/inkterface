"""source.json validation and loading, plus the shareable-package rules and the importer limits for source zips."""
import json
import stat
import zipfile

import pytest
from extlib import EXAMPLES, source_doc, source_files, source_folder, source_zip, zip_bytes
from packages_testlib import raw_zip, zinfo

from inkterface_core.extsources import SOURCE, load_source, load_source_zip, validate_source
from inkterface_core.extsources.manifest import ICAL_PROVIDES
from inkterface_core.packages import PackageError, make_zip
from inkterface_core.screens import ScreenError


def errs(doc, **kw):
    return validate_source(doc, **kw)


def has(errors, *needles):
    return any(all(n in e for n in needles) for e in errors)


# ---- valid ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["http_json", "ical", "code"])
def test_valid_manifests_of_every_kind(kind):
    assert errs(source_doc(kind=kind)) == []


def test_loaded_package_has_defaults_and_derived_outputs(tmp_path):
    p = load_source(source_folder(tmp_path, kind="http_json"))
    assert (p.interval, p.provides, p.kind, p.code_path) == (900, ("temp", "name"), "http_json", None)
    p = load_source(source_folder(tmp_path, "cal", kind="ical"))
    assert (p.provides, p.max_events, p.secret_keys) == (ICAL_PROVIDES, 5, ["url"])
    p = load_source(source_folder(tmp_path, "cod", kind="code"))
    assert p.provides == ("greeting", "minute") and p.code_path == p.root / "source.py"


@pytest.mark.parametrize("name", ["ical-calendar", "hello-code-source"])
def test_the_shipped_examples_are_valid(name):
    assert load_source(EXAMPLES / name).id == name


# ---- the top level ----------------------------------------------------------------------------------------------
def test_unknown_keys_get_a_hint_and_foreign_kind_keys_are_refused():
    e = errs(source_doc(inteval=100))
    assert has(e, "inteval", "did you mean 'interval'")
    assert has(errs(source_doc(kind="ical", fields={"a": "$.a"})), "fields", "unknown key")
    assert has(errs(source_doc(kind="http_json", provides=["a"])), "provides", "unknown key")


@pytest.mark.parametrize("missing", ["schema", "id", "name", "version", "author", "kind"])
def test_required_keys(missing):
    doc = source_doc()
    del doc[missing]
    assert has(errs(doc), missing, "required")


@pytest.mark.parametrize("over, needle", [
    ({"schema": 2}, "schema"), ({"id": "Bad_ID"}, "invalid id"), ({"version": "1.0"}, "version"), ({"kind": "rss"}, "kind"),
    ({"interval": 59}, "interval"), ({"interval": 86401}, "interval"), ({"interval": True}, "interval"), ({"interval": "900"}, "interval"),
    ({"name": ""}, "name"), ({"description": "x" * 501}, "description")])
def test_bad_values(over, needle):
    assert has(errs(source_doc(**over)), needle)


def test_interval_boundaries_are_accepted():
    assert errs(source_doc(interval=60)) == [] and errs(source_doc(interval=86400)) == []


def test_folder_name_must_match_the_id(tmp_path):
    d = source_folder(tmp_path, "one")
    d2 = d.parent / "other"
    d.rename(d2)
    with pytest.raises(ScreenError, match="must match the folder name"):
        load_source(d2)


def test_not_a_mapping():
    assert has(errs([1]), "must be an object, got list")


# ---- url / fields / ical / provides ------------------------------------------------------------------------------
@pytest.mark.parametrize("url, needle", [
    ("http://api.example.com/x", "https://"), ("ftp://x", "https://"), ("api.example.com", "https://"),
    ("https://x/{settings.nope}", "not allowed"), ("https://x/{system.cpu.load}", "not allowed"), ("https://x/{settings.city:>5}", "not allowed"),
    ("https://x/{settings.flag}", "not allowed"), ("https://x/{", "bad template"), ("", "non-empty"), ("https://x/" + "a" * 500, "too long")])
def test_url_templates(url, needle):
    doc = source_doc(url=url)
    doc["settings"].append({"key": "flag", "type": "bool", "default": False})
    assert has(errs(doc), "url", needle)


def test_url_that_opens_with_a_setting_and_numbers_are_allowed():
    doc = source_doc(url="{settings.base}/v{settings.ver}?q={settings.city}")
    doc["settings"] += [{"key": "base", "type": "string", "default": ""}, {"key": "ver", "type": "number", "default": 1}]
    assert errs(doc) == []


def test_url_is_required_and_fields_too():
    doc = source_doc()
    del doc["url"], doc["fields"]
    assert has(errs(doc), "url", "required") and has(errs(doc), "fields", "required")


@pytest.mark.parametrize("fields, needle", [
    ({}, "at least one"), ([], "at least one"), ({"Bad": "$.a"}, "output key"), ({"1a": "$.a"}, "output key"), ({"a": "$..b"}, "bad path"),
    ({"a": "x.b"}, "bad path"), ({"a": 5}, "bad path"), ({f"k{i}": "$.a" for i in range(33)}, "too many")])
def test_fields(fields, needle):
    assert has(errs(source_doc(fields=fields)), "fields", needle)


@pytest.mark.parametrize("over, needle", [
    ({"max_events": 0}, "max_events"), ({"max_events": 21}, "max_events"), ({"max_events": 2.5}, "max_events"),
    ({"timezone": "Mars/Base"}, "unknown time zone"), ({"timezone": "{settings.tz}x"}, "exactly one"), ({"timezone": "{settings.nope}"}, "not allowed")])
def test_ical_options(over, needle):
    assert has(errs(source_doc(kind="ical", **over)), needle)


def test_ical_timezone_can_be_a_plain_name():
    assert errs(source_doc(kind="ical", timezone="Europe/Berlin")) == []


@pytest.mark.parametrize("provides, needle", [
    (None, "required"), ([], "1 to 32"), (["a", "a"], "unique"), (["A"], "unique output keys"), ("a", "unique output keys"), ([f"k{i}" for i in range(33)], "1 to 32")])
def test_code_sources_must_declare_what_they_provide(provides, needle):
    doc = source_doc(kind="code")
    if provides is None:
        del doc["provides"]
    else:
        doc["provides"] = provides
    assert has(errs(doc), "provides", needle)


# ---- settings and secrets -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("setting, needle", [
    ({"key": "k", "type": "string", "default": "x", "secret": True}, "secret"),            # a secret has no default in the manifest
    ({"key": "k", "type": "number", "default": 1, "secret": True}, "secret"),
    ({"key": "k", "type": "string", "default": "", "secret": False}, "secret"),
    ({"key": "k", "type": "string", "default": "", "secret": "yes"}, "secret")])
def test_secret_flag_rules(setting, needle):
    doc = source_doc()
    doc["settings"] = [setting]
    assert has(errs(doc), "settings[0].secret", "only true")


def test_a_valid_secret_setting_and_screens_do_not_get_the_flag():
    doc = source_doc(url="https://x/{settings.k}")
    doc["settings"] = [{"key": "k", "type": "string", "default": "", "secret": True}]
    assert errs(doc) == []
    from inkterface_core.screens import validate_screen
    screen = {"schema": 1, "id": "s", "name": "S", "version": "1.0.0", "author": "a", "active": {"widgets": []},
              "settings": [{"key": "k", "type": "string", "default": "", "secret": True}]}
    assert has(validate_screen(screen), "secret", "unknown key")


# ---- files -------------------------------------------------------------------------------------------------------------
def test_code_kind_needs_source_py_and_declarative_kinds_refuse_it(tmp_path):
    d = source_folder(tmp_path, "cod", kind="code")
    (d / "source.py").unlink()
    with pytest.raises(ScreenError, match="needs a source.py"):
        load_source(d)
    d = source_folder(tmp_path, "dec", kind="http_json", extra={"source.py": "x=1"})
    with pytest.raises(ScreenError, match="only used by kind 'code'"):
        load_source(d)


def test_a_folder_cannot_be_a_screen_and_a_source(tmp_path):
    d = source_folder(tmp_path, extra={"screen.json": "{}"})
    with pytest.raises(ScreenError, match="either a screen"):
        load_source(d)


def test_source_py_size_cap(tmp_path):
    d = source_folder(tmp_path, kind="code", code="#" * (256 * 1024 + 1))
    with pytest.raises(ScreenError, match="too large"):
        load_source(d)


@pytest.mark.parametrize("sample, needle", [("[1]", "must be an object"), ('{"Bad": 1}', "output keys"), ("{", "invalid JSON"),
                                             ('{"a": 1, "a": 2}', "duplicate key"), ('{"a": NaN}', "invalid number"),
                                             ('{"a": "' + "x" * 70000 + '"}', "too large")])
def test_sample_data_is_checked(tmp_path, sample, needle):
    d = source_folder(tmp_path, extra={"sample-data.json": sample})
    with pytest.raises(ScreenError, match=needle):
        load_source(d)


def test_sample_data_is_returned(tmp_path):
    d = source_folder(tmp_path, extra={"sample-data.json": '{"temp": 3}'})
    assert load_source(d).sample_data() == {"temp": 3}
    assert load_source(source_folder(tmp_path, "other")).sample_data() == {}


def test_manifest_json_problems(tmp_path):
    d = source_folder(tmp_path)
    (d / "source.json").write_text('{"schema": 1, "schema": 1}')
    with pytest.raises(ScreenError, match="duplicate key"):
        load_source(d)
    (d / "source.json").write_text("{" + " " * (256 * 1024))
    with pytest.raises(ScreenError, match="too large"):
        load_source(d)
    (d / "source.json").unlink()
    with pytest.raises(ScreenError, match="not found"):
        load_source(d)


# ---- importer: the same hardened limits as screens --------------------------------------------------------------------------
def test_good_zip_loads(tmp_path):
    p = load_source_zip(source_zip(kind="code"), tmp_path / "w")
    assert p.id == "demo-src" and p.kind == "code"


def test_only_source_py_may_be_executable(tmp_path):
    with pytest.raises(PackageError, match="helper.py: executable file types"):
        load_source_zip(source_zip(kind="code", extra={"helper.py": "x"}), tmp_path / "w")
    with pytest.raises(PackageError, match="lib.so: executable file types"):
        load_source_zip(source_zip(kind="http_json", extra={"lib.so": "x"}), tmp_path / "w2")


@pytest.mark.parametrize("make, needle", [
    (lambda: zip_bytes(source_files(), top=None), "inside the '<id>/' folder"),
    (lambda: zip_bytes(source_files(), top="Demo"), "top-level folder must be"),
    (lambda: raw_zip([(zinfo("demo-src/source.json"), b"{}"), (zinfo("demo-src/../x"), b"x")]), "path traversal"),
    (lambda: raw_zip([(zinfo("demo-src/source.json"), b"{}"), (zinfo("/abs"), b"x")]), "absolute path"),
    (lambda: raw_zip([(zinfo("demo-src/source.json"), b"{}"), (zinfo("demo-src/l", 0o777, stat.S_IFLNK), b"/etc/passwd")]), "symlink"),
    (lambda: raw_zip([(zinfo("demo-src/source.json"), b"{}"), (zinfo("demo-src/SOURCE.JSON"), b"{}")]), "duplicate"),
    (lambda: b"not a zip", "not a valid zip"),
])
def test_hostile_zips_are_refused_before_anything_is_read(tmp_path, make, needle):
    with pytest.raises(PackageError, match=needle):
        load_source_zip(make(), tmp_path / "w")


def test_zip_limits_apply(tmp_path):
    big = {**source_files(), "blob.bin": b"\0" * (4 * 1024 * 1024 + 1)}
    with pytest.raises(PackageError, match="max 4194304"):
        load_source_zip(zip_bytes(big, top="demo-src"), tmp_path / "w")
    many = {**source_files(), **{f"f{i}.txt": b"x" for i in range(200)}}
    with pytest.raises(PackageError, match="entries"):
        load_source_zip(zip_bytes(many, top="demo-src"), tmp_path / "w2")
    bomb = {**source_files(), "bomb.txt": b"\0" * (3 * 1024 * 1024)}
    with pytest.raises(PackageError, match="compression ratio"):
        load_source_zip(zip_bytes(bomb, top="demo-src"), tmp_path / "w3")
    with pytest.raises(PackageError, match="zip is"):
        load_source_zip(b"x" * (5 * 1024 * 1024 + 1), tmp_path / "w4")


def test_invalid_manifest_in_a_zip_reports_every_problem(tmp_path):
    doc = source_doc(interval=1, kind="rss")
    with pytest.raises(PackageError) as e:
        load_source_zip(zip_bytes(source_files(doc=doc), top="demo-src"), tmp_path / "w")
    assert any("kind" in m for m in e.value.errors) and any("interval" in m for m in e.value.errors)


# ---- make_zip ---------------------------------------------------------------------------------------------------------------
def test_make_zip_builds_a_source_package_the_importer_accepts(tmp_path):
    out = make_zip(source_folder(tmp_path, kind="code", extra={"sample-data.json": "{}"}), tmp_path / "o.zip", SOURCE)
    with zipfile.ZipFile(out) as z:
        assert sorted(z.namelist()) == ["demo-src/sample-data.json", "demo-src/source.json", "demo-src/source.py"]
    assert load_source_zip(out, tmp_path / "w").id == "demo-src"


def test_make_package_script_picks_the_kind_from_the_folder(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_package", EXAMPLES / "make_package.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main([str(source_folder(tmp_path)), "-o", str(tmp_path / "s.zip")]) == 0
    assert (tmp_path / "s.zip").is_file()
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "source.json").write_text(json.dumps({"id": "bad"}))
    assert mod.main([str(tmp_path / "bad")]) == 1
