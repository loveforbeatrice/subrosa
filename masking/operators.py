from __future__ import annotations

from typing import Dict

from presidio_anonymizer.operators import Operator, OperatorType

from masking import store


class MaskTokenOperator(Operator):
    """Presidio'nun bulduğu her PII değerini msk-xxxxxxx token'ına çevirir
    ve aynı değeri lookup table'a (store) yazar, böylece geri dönüştürülebilir."""

    def operate(self, text: str = None, params: Dict = None) -> str:
        entity_type = params["entity_type"]
        return store.get_or_create_token(entity_type, text)

    def validate(self, params: Dict = None) -> None:
        pass

    def operator_name(self) -> str:
        return "mask_token"

    def operator_type(self) -> OperatorType:
        return OperatorType.Anonymize
