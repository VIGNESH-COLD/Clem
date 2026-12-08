from unittest.mock import Mock
from assistant.tools.chrome_tab import ChromeTab


def test_failed_navigation_stops_before_page_read():
    tab = ChromeTab.__new__(ChromeTab)
    tab.command = Mock(return_value={"errorText":"net::ERR_NAME_NOT_RESOLVED"})
    assert tab.interact("visit", "https://example.org").startswith("Error:")
    assert tab.command.call_count == 1


def test_field_value_must_be_verified():
    tab = ChromeTab.__new__(ChromeTab)
    tab.evaluate = Mock(return_value=False)
    assert tab.interact("fill", "Search", "Java").startswith("Error:")
