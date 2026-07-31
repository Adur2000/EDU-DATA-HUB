#!/bin/bash
set -e
echo "Running post-merge setup..."
python manage.py migrate --no-input
echo "Done."
