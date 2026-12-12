from cisco_recovery.switch_models import SUPPORTED_MODELS, is_supported, model_names


def test_at_least_ten_models_supported():
    assert len(SUPPORTED_MODELS) >= 10


def test_model_names_sorted_and_matches_catalog():
    names = model_names()
    assert names == sorted(names)
    assert set(names) == set(SUPPORTED_MODELS)


def test_is_supported_true_for_known_model():
    assert is_supported("WS-C2960X-48LPS-L") is True


def test_is_supported_false_for_unknown_model():
    assert is_supported("WS-C9999-FAKE-L") is False


def test_every_model_has_a_family():
    for model in SUPPORTED_MODELS.values():
        assert model.family
