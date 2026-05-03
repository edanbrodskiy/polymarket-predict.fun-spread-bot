import re
import unicodedata

# Common synonyms used across prediction markets
_SYNONYMS: dict[str, str] = {
    "btc/usd": "bitcoin",
    "btc": "bitcoin",
    "eth/usd": "ethereum",
    "eth": "ethereum",
    "xrp/usd": "xrp",
    "sol/usd": "solana",
    "sol": "solana",
    "doge/usd": "dogecoin",
    "doge": "dogecoin",
}


_MONTH_ABBREVS: dict[str, str] = {
    "jan": "january", "feb": "february", "mar": "march",
    "apr": "april", "jun": "june", "jul": "july",
    "aug": "august", "sep": "september", "oct": "october",
    "nov": "november", "dec": "december",
}


def normalize_title(title: str) -> str:
    text = title.lower().strip()
    # Apply synonym replacements before stripping punctuation
    for old, new in _SYNONYMS.items():
        text = re.sub(r'\b' + re.escape(old) + r'\b', new, text)
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"[^\w\s]", "", text)
    # Strip ordinal suffixes: 30th -> 30, 1st -> 1, 2nd -> 2, 3rd -> 3
    text = re.sub(r'\b(\d+)(?:st|nd|rd|th)\b', r'\1', text)
    # Expand month abbreviations for consistent matching
    for abbr, full in _MONTH_ABBREVS.items():
        text = re.sub(r'\b' + abbr + r'\b', full, text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def extract_key_entities(title: str) -> tuple[set[str], set[str], set[str]]:
    """Extract tickers, price values, and context numbers from a market title.

    Returns (tickers, prices, numbers) where:
    - tickers: uppercase words 2-5 chars that look like stock/crypto tickers
    - prices: dollar amounts ($5, $640) and numbers after above/below/over/under
    - numbers: all other numbers (non-price context)
    """
    # Extract tickers: uppercase words in parentheses like (META), (TSLA), (BTC)
    tickers = set(re.findall(r'\(([A-Z]{2,5})\)', title))

    # Also catch standalone uppercase tickers like "BTC", "ETH" (not common words)
    common_words = {"THE", "AND", "FOR", "ARE", "BUT", "NOT", "YOU", "ALL",
                    "CAN", "HER", "WAS", "ONE", "OUR", "OUT", "YES", "NO",
                    "HIS", "HOW", "ITS", "MAY", "NEW", "NOW", "OLD", "SEE",
                    "WAY", "WHO", "DID", "GET", "HAS", "HIM", "LET", "SAY",
                    "SHE", "TOO", "USE", "GTA", "PSA", "USD", "EUR", "NBA",
                    "NFL", "MLB", "NHL", "UFC", "FIFA", "WILL", "BEST",
                    "OVER", "THAN", "MOST", "FROM", "BEEN", "HAVE", "EACH",
                    "MAKE", "LIKE", "LONG", "LOOK", "MANY", "SOME", "THEM",
                    "THEN", "INTO", "YEAR", "YOUR", "JUST", "KNOW", "TAKE",
                    "COME", "WITH", "WHAT", "WHEN", "THIS", "THAT", "GAME",
                    "TEAM", "HALF", "FULL", "BACK", "FIRST", "LAST", "NEXT",
                    "ABOVE", "BELOW", "CLOSE", "PRICE", "SUPER", "AFTER"}
    standalone = set(re.findall(r'\b([A-Z]{2,5})\b', title))
    tickers |= standalone - common_words

    # Extract PRICE values — numbers with $ or after above/below/over/under
    # These are the critical values that define the market
    prices: set[str] = set()

    # $5 million, $640, $1.5M etc.
    for m in re.finditer(r'\$\s*([\d]+(?:[.,]\d+)?)\s*([kKmMbB](?:illion)?)?', title):
        val = m.group(1)
        suffix = (m.group(2) or "").lower()
        if suffix.startswith("m"):
            prices.add(val + "m")
        elif suffix.startswith("b"):
            prices.add(val + "b")
        elif suffix.startswith("k"):
            prices.add(val + "k")
        else:
            prices.add(val)

    # "above 640", "over 5 million", "below 100"
    for m in re.finditer(
        r'(?:above|below|over|under|exceed)\s+\$?\s*([\d]+(?:[.,]\d+)?)\s*([kKmMbB](?:illion)?)?',
        title, re.IGNORECASE
    ):
        val = m.group(1)
        suffix = (m.group(2) or "").lower()
        if suffix.startswith("m"):
            prices.add(val + "m")
        elif suffix.startswith("b"):
            prices.add(val + "b")
        elif suffix.startswith("k"):
            prices.add(val + "k")
        else:
            prices.add(val)

    # All other numbers (non-year)
    all_nums = set(re.findall(r'(?<!\$)\b(\d+(?:[.,]\d+)?)\b', title))
    all_nums = {n for n in all_nums
                if not (2020 <= float(n.replace(',', '')) <= 2035)}

    return tickers, prices, all_nums
