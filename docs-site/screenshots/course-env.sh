# shellcheck shell=bash
# Settings the course world's stack runs with, sourced by rebuild-world.sh and
# videos/box-stack.sh.
#
# The same public basemap production serves, so app screenshots show a real
# map. The seed adds these hosts to the course project's egress allowlist.
export LODGE_BASEMAP_STYLE_URL_LIGHT="https://tiles.openfreemap.org/styles/positron"
export LODGE_BASEMAP_STYLE_URL_DARK="https://tiles.openfreemap.org/styles/dark"
export LODGE_BASEMAP_TILE_TEMPLATE_TERRAIN="https://elevation-tiles-prod.s3.amazonaws.com/terrarium/{z}/{x}/{y}.png"
export LODGE_BASEMAP_TILE_ENCODING_TERRAIN="terrarium"
export LODGE_BASEMAP_TILE_MAX_ZOOM_TERRAIN="14"
# Course blobs stay on this machine whatever a linked .env says.
export LODGE_OBJECT_STORAGE_BACKEND="local"
