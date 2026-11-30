#!/usr/bin/env bash
# lida-ssh-entry.sh — jediný príkaz povolený pre SSH kľúč z office-server (authorized_keys command=). Ignoruje SSH_ORIGINAL_COMMAND.
# Spustí imprint MCP server (stdio) s identitou office-server: LIDA_HOME=homes/office-server (config vlastný, data = symlink na spoločnú DB).
exec env LIDA_HOME=/opt/office/projekt_7a870/homes/office-server python3 /opt/office/projekt_7a870/scripts/imprint_mcp_server.py
