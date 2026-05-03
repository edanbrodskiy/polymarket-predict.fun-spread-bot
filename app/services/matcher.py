from rapidfuzz import fuzz
from loguru import logger

from app.models.market import Market
from app.utils.normalization import normalize_title, extract_key_entities


MatchedPair = tuple[Market, Market, str]  # (polymarket_market, predictfun_market, match_type)

MATCH_THRESHOLD = 85


def _entities_compatible(title_a: str, title_b: str) -> bool:
    """Check that key entities (tickers, prices) match between two titles."""
    tickers_a, prices_a, _ = extract_key_entities(title_a)
    tickers_b, prices_b, _ = extract_key_entities(title_b)

    # If both have tickers, they must overlap
    if tickers_a and tickers_b and not tickers_a & tickers_b:
        return False

    # If both have price values, they must match exactly
    if prices_a and prices_b and prices_a != prices_b:
        return False

    return True


def _match_by_condition_id(
    polymarket_markets: list[Market],
    predictfun_markets: list[Market],
) -> tuple[list[MatchedPair], set[str], set[str]]:
    """Match markets using Predict.fun's polymarketConditionIds field.

    Returns matched pairs and sets of used IDs from both platforms.
    """
    # Build index: polymarket conditionId -> market
    poly_by_condition: dict[str, Market] = {}
    for m in polymarket_markets:
        if m.condition_id:
            poly_by_condition[m.condition_id.lower()] = m

    matched: list[MatchedPair] = []
    used_poly: set[str] = set()
    used_pred: set[str] = set()

    for pred_market in predictfun_markets:
        if not pred_market.polymarket_condition_ids:
            continue

        for cond_id in pred_market.polymarket_condition_ids:
            poly_market = poly_by_condition.get(cond_id.lower())
            if poly_market and poly_market.id not in used_poly:
                matched.append((poly_market, pred_market, "conditionId"))
                used_poly.add(poly_market.id)
                used_pred.add(pred_market.id)
                logger.debug(
                    f"Matched (conditionId): "
                    f"'{poly_market.title}' <-> '{pred_market.title}'"
                )
                break

    return matched, used_poly, used_pred


def match_markets(
    polymarket_markets: list[Market],
    predictfun_markets: list[Market],
    threshold: int = MATCH_THRESHOLD,
) -> list[MatchedPair]:
    # Phase 1: Exact match by conditionId (most reliable)
    matched, used_poly, used_pred = _match_by_condition_id(
        polymarket_markets, predictfun_markets
    )
    logger.info(f"Phase 1 (conditionId): matched {len(matched)} pairs")

    # Phase 2: Fuzzy match on remaining markets (exclude negRisk — short
    # sub-market titles like "0-5" or "UConn" cause false positives)
    remaining_poly = [
        m for m in polymarket_markets
        if m.id not in used_poly and not m.is_neg_risk
    ]
    remaining_pred = [
        m for m in predictfun_markets
        if m.id not in used_pred and not m.is_neg_risk
    ]

    # Precompute normalized titles and entities
    poly_data = [
        (m, normalize_title(m.title), extract_key_entities(m.title))
        for m in remaining_poly
    ]
    pred_data = [
        (m, normalize_title(m.title), extract_key_entities(m.title))
        for m in remaining_pred
    ]

    for pred_market, pred_norm, (pred_tickers, pred_prices, _) in pred_data:
        best_score = 0.0
        best_match: Market | None = None

        for poly_market, poly_norm, (poly_tickers, poly_prices, _) in poly_data:
            if poly_market.id in used_poly:
                continue

            # Fast entity check with precomputed values
            if pred_tickers and poly_tickers and not pred_tickers & poly_tickers:
                continue
            if pred_prices and poly_prices and pred_prices != poly_prices:
                continue

            score = fuzz.token_sort_ratio(pred_norm, poly_norm)

            # Guard against false positives where titles are structurally
            # identical but differ in one key word (e.g. "Arc" vs "Kalshi",
            # "Asia" vs "Australia", "Africa" vs "Algeria").
            # Compare words unique to each side — if both sides have
            # unique words that don't match, it's a different market.
            if score >= threshold:
                words_a = set(pred_norm.split())
                words_b = set(poly_norm.split())
                unique_a = words_a - words_b
                unique_b = words_b - words_a
                if unique_a and unique_b:
                    # Substring trap: one word containing another
                    # (e.g. "asia" in "australia") inflates similarity.
                    # If any unique word is a proper substring of a
                    # word on the other side, reject the match.
                    substring_trap = False
                    for wa in unique_a:
                        for wb in unique_b:
                            if len(wa) >= 3 and len(wb) >= 3 and wa != wb:
                                if wa in wb or wb in wa:
                                    substring_trap = True
                                    break
                        if substring_trap:
                            break
                    if substring_trap:
                        continue

                    unique_sim = fuzz.ratio(
                        " ".join(sorted(unique_a)),
                        " ".join(sorted(unique_b)),
                    )
                    if unique_sim < 80:
                        continue

            if score > best_score:
                best_score = score
                best_match = poly_market

        if best_match and best_score >= threshold:
            matched.append((best_match, pred_market, "fuzzy"))
            used_poly.add(best_match.id)
            logger.debug(
                f"Matched ({best_score:.0f}%): "
                f"'{best_match.title}' <-> '{pred_market.title}'"
            )

    logger.info(f"Total matched: {len(matched)} market pairs")
    return matched
