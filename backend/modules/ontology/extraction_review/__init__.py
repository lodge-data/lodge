"""Hold document extraction for review before it reaches the graph.

``settings`` reads the project switch, ``hold`` stores a pending review instead
of persisting, ``items`` renders and filters the reviewable items, and
``decisions`` accepts (persisting the reviewed items) or rejects a review.
"""
