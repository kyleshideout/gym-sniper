#!/bin/bash
# ===========================================
# Gym Sniper - Setup Script (Mac/Linux)
# ===========================================

echo "🎾 Gym Sniper Setup"
echo "===================="
echo ""

# Check Python
echo "Checking Python..."
if ! command -v python3 &> /dev/null; then
    echo "❌ Python 3 not found. Please install Python 3.8+ from python.org"
    exit 1
fi
echo "✓ Python found: $(python3 --version)"
echo ""

# Install dependencies
echo "Installing Python packages..."
pip3 install -r requirements.txt
if [ $? -ne 0 ]; then
    echo "❌ Failed to install packages"
    exit 1
fi
echo "✓ Packages installed"
echo ""

# Install Playwright browser
echo "Installing browser (this may take a minute)..."
python3 -m playwright install chromium
if [ $? -ne 0 ]; then
    echo "❌ Failed to install browser"
    exit 1
fi
echo "✓ Browser installed"
echo ""

# Create .env if it doesn't exist
if [ ! -f .env ]; then
    echo "Creating .env file..."
    cp .env.example .env
    echo "✓ Created .env file"
    echo ""
    echo "⚠️  IMPORTANT: Edit .env with your gym credentials!"
    echo "   Open .env in a text editor and fill in:"
    echo "   GYM_USERNAME=your_username"
    echo "   GYM_PASSWORD=your_password"
else
    echo "✓ .env file already exists"
fi

echo ""
echo "===================="
echo "✅ Setup complete!"
echo "===================="
echo ""
echo "Next steps:"
echo "  1. Edit .env with your gym credentials"
echo "  2. Run: python3 reserve_squash.py --inspect"
echo "  3. Update SELECTORS in reserve_squash.py based on what you see"
echo "  4. Test: python3 reserve_squash.py --book"
echo "  5. Snipe: python3 reserve_squash.py --snipe"
echo ""
