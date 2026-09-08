"""
Single source of truth for known dam sites.

WHY THIS FILE EXISTS:
Previously `DAMS = {...}` was only defined inside build_datasets.py.
main.py had no way to know where a dam's actual center point was, so the
breach location was hardcoded to grid cell (10, 10) for every single dam
-- meaning switching dam_id changed the terrain but never actually placed
the breach at the real dam. Both build_datasets.py and main.py now import
this one dict, so there's exactly one place to add/edit a dam.
"""

DAMS = {
    "bhakra": {
        "bbox": [31.35, 76.30, 31.55, 76.50],
        "center": [31.41083, 76.43333],   # verified via Wikipedia
        "name": "Bhakra Dam",
    },
    "hirakud": {
        "bbox": [21.50, 83.75, 21.70, 83.95],
        "center": [21.57, 83.87],          # verified via Wikipedia
        "name": "Hirakud Dam",
    },
    "khadakwasla": {
        "bbox": [18.35, 73.45, 18.55, 73.65],
        "center": [18.45306, 73.54111],
        "name": "Khadakwasla Dam (1961 failure)",
    },
    
}