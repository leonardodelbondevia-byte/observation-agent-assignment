"""Deterministic tools for the /observe flow.

Claude Code is the runtime: it starts the subagents and calls these commands.
Nothing in this package calls a model, starts an agent or uses the network. It
prepares the batches, checks every answer against the raw messages, computes
the figures and publishes to output/observe/ only.
"""
