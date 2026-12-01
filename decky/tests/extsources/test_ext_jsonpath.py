"""The JSONPath subset used by http_json sources."""
import pytest

from inkterface_core.extsources import jsonpath as J

DOC = {"main": {"temp": 3.5, "list": [10, 20, 30]}, "items": [{"n": "a", "tags": ["x", "y"]}, {"n": "b"}, 7], "a-b": 1, "k k": 2,
       "map": {"p": {"v": 1}, "q": {"v": 2}}}


def ev(path, doc=DOC):
    return J.evaluate(J.parse(path), doc)


@pytest.mark.parametrize("path, want", [
    ("$", DOC), ("$.main.temp", 3.5), ("$['main']['temp']", 3.5), ('$["main"].temp', 3.5), ("$.main.list[0]", 10),
    ("$.main.list[-1]", 30), ("$.a-b", 1), ("$['k k']", 2), ("$.items[0].tags[1]", "y"),
    ("$.items[*].n", ["a", "b", None]),           # an element without the member gives None in its slot
    ("$.items[*].tags[0]", ["x", None, None]), ("$.map[*].v", [1, 2]), ("$.main.list[*]", [10, 20, 30]),
])
def test_paths_that_match(path, want):
    assert ev(path) == want


@pytest.mark.parametrize("path", ["$.nope", "$.main.nope", "$.main.list[3]", "$.main.list[-4]", "$.main.temp.x", "$.main.temp[0]",
                                   "$.main[0]", "$.items.n", "$.items[2].n"])
def test_paths_that_do_not_match_give_none(path):
    assert ev(path) is None


def test_wildcard_on_a_scalar_gives_an_empty_list():
    assert ev("$.main.temp[*]") == []


def test_wildcard_visits_at_most_max_fanout():
    assert len(J.evaluate(J.parse("$[*]"), list(range(5000)))) == J.MAX_FANOUT


@pytest.mark.parametrize("path, why", [
    ("main.temp", "start with"), ("", "start with"), ("$..temp", "'..'"), ("$.items[?(@.n)]", "unsupported subscript"),
    ("$.items[1:2]", "unsupported subscript"), ("$.items[0,1]", "unsupported subscript"), ("$.", "member name"), ("$.main[", "unclosed"),
    ("$['a\"]", "unsupported subscript"), ("$.a b", "unexpected"), ("$.main()", "unexpected"), ("$." + "a" * 300, "too long"),
    ("$" + ".a" * 17, "too many segments"), ("$[99999999999]", "unsupported subscript"), ("$['a\\'b']", "unsupported subscript")])
def test_paths_outside_the_subset_are_rejected(path, why):
    with pytest.raises(J.PathError, match=why):
        J.parse(path)


def test_non_string_path_is_rejected():
    with pytest.raises(J.PathError):
        J.parse(None)
