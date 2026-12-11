"""Unit tests for deterministic PII scrubbing."""

from triage_app.services.pii_scrubber import scrub_pii


def test_scrubs_email_phone_ip_and_account_id():
    raw = (
        "Hi, I'm Alice Smith (alice.smith@acme.io). Call +1-415-555-0199. "
        "Host 192.168.10.42 returned 500 for acct_88412."
    )
    result = scrub_pii(raw)

    assert "alice.smith@acme.io" not in result.scrubbed_text
    assert "+1-415-555-0199" not in result.scrubbed_text
    assert "192.168.10.42" not in result.scrubbed_text
    assert "Alice Smith" not in result.scrubbed_text
    assert "acct_88412" not in result.scrubbed_text

    assert "[EMAIL]" in result.scrubbed_text
    assert "[PHONE]" in result.scrubbed_text
    assert "[IP]" in result.scrubbed_text
    assert "[USER]" in result.scrubbed_text
    assert "[ID]" in result.scrubbed_text
    assert "500" in result.scrubbed_text
    assert result.total_redactions >= 5


def test_scrubs_secrets_and_cards_without_touching_http_codes_or_versions():
    raw = (
        "Checkout v2.4.1 failed with HTTP 502 and 504 timeout. "
        "Authorization: Bearer abcdef1234567890xyz and api_key=super_secret_999. "
        "Card 4111-2222-3333-4444 declined."
    )
    result = scrub_pii(raw)

    assert "abcdef1234567890xyz" not in result.scrubbed_text
    assert "super_secret_999" not in result.scrubbed_text
    assert "4111-2222-3333-4444" not in result.scrubbed_text
    assert "[SECRET]" in result.scrubbed_text
    assert "[CARD]" in result.scrubbed_text
    assert "v2.4.1" in result.scrubbed_text
    assert "502" in result.scrubbed_text
    assert "504" in result.scrubbed_text


def test_does_not_redact_common_verbs_after_im():
    raw = "I'm Getting 500 errors and I'm Unable to open billing page."
    result = scrub_pii(raw)
    assert result.scrubbed_text == raw
    assert result.total_redactions == 0


def test_scrubs_ip_at_sentence_end_but_preserves_version_strings():
    raw = "Timeout from 10.20.30.40. Client running v2.4.1.0."
    result = scrub_pii(raw)
    assert result.scrubbed_text == "Timeout from [IP]. Client running v2.4.1.0."
    assert result.redaction_counts["ip"] == 1

