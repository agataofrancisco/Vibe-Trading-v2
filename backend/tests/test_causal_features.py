"""Teste adversarial do oráculo plantado para o registo de features causais.

Verifica que uma feature com retorno de t+1 (dados futuros) é rejeitada
pelo registo causal, impedindo look-ahead em loops LLM e Strategy Studio.
"""

from __future__ import annotations

import pandas as pd
import pytest

from backend.research.causal_features import (
    CausalFeatureContract,
    CausalFeatureRegistry,
    UnknownFeatureError,
    default_registry,
    require_feature,
)


def test_oracle_feature_rejected_by_default_registry():
    """Um oráculo com retorno de t+1 não deve estar no registo padrão."""
    # O oráculo não está registado — require_feature deve falhar
    with pytest.raises(UnknownFeatureError, match="não está no registo causal"):
        require_feature("oracle_return_t_plus_1")


def test_register_oracle_with_future_offset_is_rejected():
    """Registrar uma feature com future_offset != 0 deve levantar ValueError."""
    registry = CausalFeatureRegistry()

    def oracle_fn(ctx: dict) -> float:
        return float(ctx["close_t_plus_1"])

    with pytest.raises(ValueError, match="future_offset != 0"):
        registry.register(
            name="oracle_return_t_plus_1",
            fn=oracle_fn,
            input_columns=("close_t_plus_1",),
            future_offset=1,  # <- dados futuros não são causais
        )


def test_register_causal_feature_is_allowed():
    """Uma feature causal (future_offset=0) pode ser registada normalmente."""
    registry = CausalFeatureRegistry()

    def sma_fn(ctx: dict) -> float:
        closes = ctx["closes"]
        return sum(closes) / len(closes)

    registry.register(
        name="sma_20",
        fn=sma_fn,
        input_columns=("closes",),
        output_type="float",
        lookback_bars=20,
        future_offset=0,
    )

    assert registry.has("sma_20")
    contract = registry.contract("sma_20")
    assert contract.name == "sma_20"
    assert contract.future_offset == 0
    assert contract.lookback_bars == 20


def test_resolve_unregistered_feature_raises_key_error():
    """Resolver uma feature não registada levanta KeyError."""
    registry = CausalFeatureRegistry()
    with pytest.raises(KeyError, match="não registada"):
        registry.resolve("inexistente")


def test_default_registry_starts_empty():
    """O registo padrão começa vazio — nenhuma feature pré-carregada."""
    assert len(default_registry.names()) == 0


def test_causal_feature_contract_future_offset_validation():
    """O contrato rejeita future_offset != 0 na construção direta."""
    with pytest.raises(ValueError, match="future_offset != 0"):
        CausalFeatureContract(
            name="bad_feature",
            future_offset=5,
        )


def test_registry_resolve_returns_callable():
    """Resolver uma feature registada devolve uma função chamável."""
    registry = CausalFeatureRegistry()

    def my_feature(ctx: dict) -> float:
        return 42.0

    registry.register(name="my_feature", fn=my_feature)
    resolved = registry.resolve("my_feature")
    assert resolved({}) == 42.0


def test_registry_names_sorted():
    """names() devolve nomes ordenados alfabeticamente."""
    registry = CausalFeatureRegistry()
    registry.register(name="zebra", fn=lambda ctx: 1)
    registry.register(name="alpha", fn=lambda ctx: 2)
    registry.register(name="monkey", fn=lambda ctx: 3)
    assert registry.names() == ("alpha", "monkey", "zebra")


def test_default_registry_can_register_and_require():
    """O registo padrão permite registar e depois requerer uma feature."""

    def volatility(ctx: dict) -> float:
        return float(ctx["atr"])

    default_registry.register(
        name="atr_14",
        fn=volatility,
        input_columns=("atr",),
        output_type="float",
        lookback_bars=14,
        future_offset=0,
    )

    fn = require_feature("atr_14")
    assert fn({"atr": 1.5}) == 1.5
