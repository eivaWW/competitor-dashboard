#!/bin/bash
# Start the AI Weekly Digest app
# Usage: ./start.sh

cd "$(dirname "$0")"

# Check for API key
if [ -z "$ANTHROPIC_API_KEY" ]; then
  if grep -q "^ANTHROPIC_API_KEY=your_key" .env 2>/dev/null || ! grep -q "ANTHROPIC_API_KEY=." .env 2>/dev/null; then
    echo ""
    echo "  No ANTHROPIC_API_KEY found."
    echo "  Add it to .env:  ANTHROPIC_API_KEY=sk-ant-..."
    echo "  Get one at: https://console.anthropic.com"
    echo ""
    echo "  The app will still run but won't have AI-curated marketing picks."
    echo ""
  fi
fi

echo "Starting AI Weekly Digest at http://localhost:5001"
echo "Press Ctrl+C to stop."
echo ""

python3 app.py
