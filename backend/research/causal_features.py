"""Registro de features com contrato causal para loops LLM e Strategy Studio.

Uma feature registada tem um contrato que garante acesso apenas a dados
disponíveis à data da decisão (point-in-time). Features fora do registo
não são invocáveis, impedindo oráculos com look-ahead (ex: retorno de t+1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

FeatureFn = Callable[[Mapping[str, Any]], Any]


@dataclass(frozen=True)
class CausalFeatureContract:
    """Contrato causal de uma feature.

    Attributes:
        name: Nome da feature.
        input_columns: Colunas de entrada necessárias (nomes de colunas do DataFrame).
        output_type: Tipo esperado da saída ("float", "int", "str", "bool").
        lookback_bars: Número de barras históricas necessárias (0 = apenas barra atual).
        future_offset: Deslocamento futuro permitido (Sempre 0 para contrato causal).
    """

    name: str
    input_columns: tuple[str, ...] = ()
    output_type: str = "float"
    lookback_bars: int = 0
    future_offset: int = 0

    def __post_init__(self) -> None:
        if self.future_offset != 0:
            raise ValueError(
                f"Feature '{self.name}' tem future_offset != 0: contrato causal exige future_offset=0"
            )


class CausalFeatureRegistry:
    """Allowlist de features com contrato causal.

    Só features registadas podem ser invocadas por agentes, loops LLM
    ou Strategy Studio. Uma tentativa de usar uma feature não registada
    levanta ``UnknownFeatureError``.
    """

    def __init__(self) -> None:
        self._contracts: dict[str, CausalFeatureContract] = {}
        self._implementations: dict[str, FeatureFn] = {}

    def register(
        self,
        name: str,
        fn: FeatureFn,
        *,
        input_columns: tuple[str, ...] = (),
        output_type: str = "float",
        lookback_bars: int = 0,
        future_offset: int = 0,
    ) -> None:
        """Regista uma feature com contrato causal."""
        contract = CausalFeatureContract(
            name=name,
            input_columns=input_columns,
            output_type=output_type,
            lookback_bars=lookback_bars,
            future_offset=future_offset,
        )
        self._contracts[name] = contract
        self._implementations[name] = fn

    def has(self, name: str) -> bool:
        """Verifica se a feature está registada."""
        return name in self._contracts

    def contract(self, name: str) -> CausalFeatureContract:
        """Devolve o contrato da feature. Levanta KeyError se não registada."""
        if name not in self._contracts:
            raise KeyError(f"Feature não registada: {name}")
        return self._contracts[name]

    def resolve(self, name: str) -> FeatureFn:
        """Devolve a implementação da feature. Levanta KeyError se não registada."""
        if name not in self._implementations:
            raise KeyError(f"Feature não registada: {name}")
        return self._implementations[name]

    def names(self) -> tuple[str, ...]:
        """Devolve todos os nomes de features registadas."""
        return tuple(sorted(self._contracts.keys()))


class UnknownFeatureError(KeyError):
    """Levantado quando uma feature não está no registo causal."""


# Registo padrão compartilhado por agentes, loops LLM e Strategy Studio.
default_registry = CausalFeatureRegistry()


def require_feature(name: str) -> FeatureFn:
    """Resolve uma feature do registo padrão. Levanta UnknownFeatureError se ausente."""
    if not default_registry.has(name):
        raise UnknownFeatureError(
            f"Feature '{name}' não está no registo causal. "
            f"Registre-a antes de usar em agentes, loops LLM ou Strategy Studio."
        )
    return default_registry.resolve(name)


__all__ = [
    "CausalFeatureContract",
    "CausalFeatureRegistry",
    "UnknownFeatureError",
    "default_registry",
    "require_feature",
]
