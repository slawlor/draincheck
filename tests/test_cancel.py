import unittest

from draincheck.cancel import cancellation_hint

# Every service the directory is required to cover.
REQUIRED = [
    "Netflix", "Spotify", "Hulu", "Disney+", "YouTube Premium", "Apple",
    "Amazon Prime", "Adobe", "Microsoft", "Google", "Dropbox", "Notion",
    "GitHub", "NYTimes", "Peloton", "Strava", "DoorDash DashPass",
    "Uber One", "PlayStation", "Xbox", "Nintendo", "Costco", "SiriusXM",
    "Audible", "Paramount+", "Crave", "Tidal", "1Password", "NordVPN",
    "ChatGPT", "LinkedIn", "Patreon", "The Economist",
    "Globe and Mail",
]


class TestCancel(unittest.TestCase):
    def test_known_hints(self):
        self.assertIn("netflix.com/account", cancellation_hint("Netflix"))
        self.assertIn("spotify.com/account", cancellation_hint("Spotify"))
        self.assertIn("disneyplus.com", cancellation_hint("Disney+"))
        self.assertIn("nytimes.com/account", cancellation_hint("NYTimes"))
        self.assertIn("theglobeandmail.com",
                      cancellation_hint("Globe and Mail"))

    def test_coverage_at_least_25(self):
        self.assertGreaterEqual(len(REQUIRED), 25)
        for merchant in REQUIRED:
            with self.subTest(merchant=merchant):
                self.assertIsNotNone(cancellation_hint(merchant))

    def test_case_insensitive_substring_matching(self):
        self.assertIsNotNone(cancellation_hint("NETFLIX.COM"))
        self.assertIsNotNone(cancellation_hint("spotify usa"))
        self.assertIsNotNone(cancellation_hint("The Globe and Mail"))
        self.assertIsNotNone(cancellation_hint("DISNEY PLUS"))
        self.assertIsNotNone(cancellation_hint("OpenAI"))
        self.assertIsNotNone(cancellation_hint("DashPass"))

    def test_specific_beats_generic(self):
        self.assertIn("youtube.com",
                      cancellation_hint("YouTube Premium"))
        self.assertIn("Xbox", cancellation_hint("Xbox Game Pass"))
        self.assertIn("audible.com", cancellation_hint("Audible"))
        self.assertIn("amazon.com/prime",
                      cancellation_hint("Amazon Prime"))

    def test_unknown_returns_none(self):
        self.assertIsNone(cancellation_hint("Iron Paradise Gym"))
        self.assertIsNone(cancellation_hint("Hydro One"))
        self.assertIsNone(cancellation_hint(""))
        self.assertIsNone(cancellation_hint("   "))

    def test_no_tracking_or_affiliate_links(self):
        for merchant in REQUIRED:
            hint = cancellation_hint(merchant)
            with self.subTest(merchant=merchant):
                self.assertNotIn("http", hint)
                self.assertNotIn("?", hint)
                self.assertNotIn("utm", hint.lower())


if __name__ == "__main__":
    unittest.main()
