"""Shared context-pack pipeline pieces.

Extracted from ``engram.commands.context`` when the injection hooks (T-216)
became its second non-CLI caller: reaching into a click module for
``_load_assets`` would have been the fourth place in the tree that knows how
to turn the graph DB into gate ``Asset``s.
"""

from engram.context.loading import lexical_text, load_assets, semantic_signals

__all__ = ["lexical_text", "load_assets", "semantic_signals"]
