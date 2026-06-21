"""Conversation (messaging) RL layer for ChadAI.

Reads real Match.com message threads, scores how interested each match is and
whether the bot is being ghosted, generates replies with a self-improving reply
policy, sends them, and learns from the outcome (got a reply / interest went
up / got ghosted).
"""
