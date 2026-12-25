"""Scrub storyboards: one small frame per keyframe, packed into JPEG sprite sheets.

A player shows the nearest storyboard tile instantly while the playhead is
dragged and decodes the exact frame behind it. Generation runs in a worker
(``backend/workers/video_storyboards.py``); the files API only reports status,
queues generation, and serves sheets.
"""
