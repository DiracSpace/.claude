"""Finds the account a GBM+ request is for. Shared by the scripts that read orders and positions."""

from typing import Any

import gbm_http
from gbm_http import GbmClient, ServiceError


def number(value: Any) -> float:
    """A JSON number as a float; anything else (a missing field, a string) is 0."""
    return float(value) if isinstance(value, (int, float)) else 0.0


def find_account(client: GbmClient, template: str) -> tuple[str, str]:
    """The id the order and position requests take, and the account's UUID, for the account of this template.

    The first contract is used. Both ids are masked in every later message of the client and never printed or saved.
    """
    contracts: Any = client.get(gbm_http.CONTRACTS_URL)
    if not isinstance(contracts, list) or not contracts or not isinstance(contracts[0], dict):
        raise ServiceError("GBM listed no contract")
    contract_id: str = str(contracts[0].get("contract_id", ""))
    if not contract_id:
        raise ServiceError("GBM listed no contract")
    client.remember(contract_id)
    accounts: Any = client.get(f"{gbm_http.API_HOST}/v2/contracts/{contract_id}/accounts")
    if not isinstance(accounts, list):
        raise ServiceError("GBM listed no accounts")
    for item in accounts:
        if isinstance(item, dict) and item.get("management_type_template") == template:
            legacy: str = str(item.get("legacy_contract_id", ""))
            uuid: str = str(item.get("account_id", ""))
            client.remember(legacy)
            client.remember(uuid)
            return legacy, uuid
    raise ServiceError(f"the contract has no `{template}` account")
