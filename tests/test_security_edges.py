from app.security import hash_password, verify_password


def test_unknown_password_hash_is_rejected():
    assert (
        verify_password(
            "BezpecneHeslo2027",
            "this-is-not-a-valid-password-hash",
        )
        is False
    )


def test_wrong_password_is_not_accepted():
    valid_hash = hash_password("CorrectPassword2027")

    assert (
        verify_password(
            "WrongPassword2027",
            valid_hash,
        )
        is False
    )
