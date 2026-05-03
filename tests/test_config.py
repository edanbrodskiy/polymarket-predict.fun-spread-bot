from app.config import Settings


def test_excluded_categories_accepts_comma_list(monkeypatch):
    monkeypatch.setenv("EXCLUDED_CATEGORIES", "Sports, Politics")

    settings = Settings(_env_file=None)

    assert settings.excluded_categories == ["Sports", "Politics"]


def test_excluded_categories_accepts_json_list(monkeypatch):
    monkeypatch.setenv("EXCLUDED_CATEGORIES", '["Sports", "Politics"]')

    settings = Settings(_env_file=None)

    assert settings.excluded_categories == ["Sports", "Politics"]
