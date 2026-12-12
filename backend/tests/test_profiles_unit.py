import pytest

from backend.app.auth.domain import AuthError, Profile


@pytest.mark.parametrize(
    "phone",
    ["+70000000000", "80000000000", "+7 (000) 000-00-00", "8 (000)\u00a0000-00-00"],
)
def test_normalizes_phone(phone: str) -> None:
    assert (
        Profile.from_input("Name", phone, "Bank", "cat_01", None, None).phone
        == "+70000000000"
    )


@pytest.mark.parametrize(
    "phone",
    [
        "+17000000000",
        "+7000000000",
        "+700000000000",
        "70000000000",
        "+7 (00) 0000-00-00",
        "+7 000 000 00 0x",
        "+7 ０００ 000 00 00",
        "+7 000/000/0000",
    ],
)
def test_rejects_invalid_phones(phone: str) -> None:
    with pytest.raises(AuthError) as error:
        Profile.from_input("Name", phone, "Bank", "cat_01", None, None)
    assert error.value.field_name == "phone"
