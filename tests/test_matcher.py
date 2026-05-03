from app.models.market import Market
from app.services.matcher import match_markets


def test_match_markets_prefers_condition_id():
    poly = Market(
        id="poly-1",
        title="Will BTC close above $100k?",
        platform="polymarket",
        condition_id="0xABC",
    )
    pred = Market(
        id="pred-1",
        title="Bitcoin above $100k?",
        platform="predictfun",
        polymarket_condition_ids=["0xabc"],
    )

    matches = match_markets([poly], [pred])

    assert matches == [(poly, pred, "conditionId")]


def test_match_markets_rejects_different_price_entities():
    poly = Market(
        id="poly-1",
        title="Will BTC close above $100k?",
        platform="polymarket",
    )
    pred = Market(
        id="pred-1",
        title="Will BTC close above $200k?",
        platform="predictfun",
    )

    assert match_markets([poly], [pred]) == []
