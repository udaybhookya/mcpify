"""The LangGraph pipeline.

        ┌─────────┐
        │ ingest  │
        └────┬────┘
        ┌────▼────┐      not OpenAPI      ┌─────────────┐
        │  parse  ├──────────────────────►│ llm_extract │
        └────┬────┘                       └──────┬──────┘
             │ OpenAPI                          │
        ┌────▼────┐◄────────────────────────────┘
        │ curate  │   (agentic: naming, descriptions, selection)
        └────┬────┘
        ┌────▼─────┐
        │ generate │◄───────────┐
        └────┬─────┘            │
        ┌────▼─────┐   fail &   │
        │ validate ├── retries ─┤ repair (bounded)
        └────┬─────┘   left     │
             │ pass / out of retries
            END
"""

from __future__ import annotations

from langgraph.graph import END, StateGraph

from app.agents import nodes
from app.agents.state import PipelineState


def build_graph():
    g = StateGraph(PipelineState)

    g.add_node("ingest", nodes.ingest)
    g.add_node("parse", nodes.parse)
    g.add_node("llm_extract", nodes.llm_extract)
    g.add_node("curate", nodes.curate)
    g.add_node("generate", nodes.generate)
    g.add_node("validate", nodes.validate)
    g.add_node("repair", nodes.repair)

    g.set_entry_point("ingest")
    g.add_edge("ingest", "parse")
    g.add_conditional_edges(
        "parse",
        nodes.route_after_parse,
        {"curate": "curate", "llm_extract": "llm_extract", "fail": END},
    )
    g.add_conditional_edges(
        "llm_extract",
        nodes.route_after_extract,
        {"curate": "curate", "fail": END},
    )
    g.add_edge("curate", "generate")
    g.add_edge("generate", "validate")
    g.add_conditional_edges(
        "validate",
        nodes.route_after_validate,
        {"repair": "repair", "done": END},
    )
    g.add_edge("repair", "generate")

    return g.compile()


pipeline = build_graph()
