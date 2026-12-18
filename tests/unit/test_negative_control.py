import pytest

def test_negative_control_skip():
    pytest.skip("negative control: an unlisted skip must turn CI red")

def test_negative_control_failure():
    assert False, "negative control: a failing test must turn CI red"
