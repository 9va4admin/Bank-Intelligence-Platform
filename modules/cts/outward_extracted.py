"""What the outward verification screen may be told about a scanned instrument: masked and bucketed values only
(never the payee name, exact amount or full account number). A value that was not read is left out."""
import re

from shared.utils.cheque_amount import parse_amount_figures
from shared.utils.masking import mask_account_number, mask_amount, mask_customer_name


def build_extracted_fields(*, payee=None, amount_figures=None, date=None, micr_line=None, account_number=None) -> dict:
    out: dict[str, str] = {}
    if date:
        out["date"] = str(date)
    if payee and str(payee).strip():
        out["payee"] = mask_customer_name(str(payee))
    amount = parse_amount_figures(amount_figures) if amount_figures else None
    if amount is not None:
        out["amount_figures"] = mask_amount(float(amount))
    groups = re.findall(r"\d+", str(micr_line or ""))
    if len(groups) >= 2 and len(groups[0]) == 6 and len(groups[1]) == 9:
        out["micr"] = f"{groups[0]} {groups[1]}"
        out["bank_micr"] = groups[1]
    if account_number:
        out["account_suffix"] = mask_account_number(str(account_number))
    return out
