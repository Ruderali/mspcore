import pickle

import pytest

from mspcore import SecretString
from mspcore.secret import reveal


def test_masks_repr_and_str() -> None:
    s = SecretString("hunter2")
    assert repr(s) == "SecretString('**********')"
    assert str(s) == "**********"
    assert f"{s}" == "**********"
    assert "hunter2" not in repr([s, {"k": s}])
    assert s.get_secret_value() == "hunter2"


def test_wrapping_and_types() -> None:
    s = SecretString(SecretString("x"))
    assert s.get_secret_value() == "x"
    with pytest.raises(TypeError):
        SecretString(123)  # type: ignore[arg-type]


def test_len_bool_eq_hash() -> None:
    assert len(SecretString("abc")) == 3
    assert not SecretString("")
    assert SecretString("a") == SecretString("a")
    assert SecretString("a") != SecretString("b")
    assert SecretString("a") != "a"
    with pytest.raises(TypeError):
        hash(SecretString("a"))


def test_pickle_roundtrip() -> None:
    s = pickle.loads(pickle.dumps(SecretString("p")))
    assert s.get_secret_value() == "p"


def test_reveal() -> None:
    assert reveal(None) is None
    assert reveal("x") == "x"
    assert reveal(SecretString("y")) == "y"
