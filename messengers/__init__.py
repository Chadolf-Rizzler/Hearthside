"""Chat services beside her stage: one channel interface, Telegram first (a Discord adapter fits behind it too).

A channel is a separate supervised process (`python -m messengers`): it joins the brain as one more Socket.IO
client, so every text it delivers is a turn of the same conversation (same history, persona, memory, tools) and
its reply never reaches the page, hence no speech.
"""
