"""Argus Governance Control Plane.

Camada operacional de governança de dados e IA, local-first e independente de nuvem:
catálogo, RBAC com ciclo de vida de acessos, SLAs/incidentes de qualidade, lineage com análise
de impacto, FinOps/showback, inventário de IA, KPIs e auditoria com hash encadeado.

Reutiliza (não duplica): contratos de ``data_quality/contracts``, contratos de Data Product de
``data-platform/data-products``, eventos OpenLineage de ``lakehouse/lineage``. Ver
``docs/governance/AUDITORIA_REUSO.md`` e ``docs/decisions/ADR-028-governance-control-plane.md``.
"""

__version__ = "0.1.0"
