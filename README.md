# Gym Squash Court Sniper

Automatically book squash court slots the instant they become available at midnight. Supports multiple users running concurrently.

---

## Table of Contents

1. [Quick Start](#quick-start)
2. [Setup](#setup)
3. [Configuration](#configuration)
4. [Multi-User Setup](#multi-user-setup)
5. [Usage](#usage)
6. [Troubleshooting](#troubleshooting)

---

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt
playwright install chromium

# 2. Set up credentials
# Edit .env with your gym login (see Setup below)

# 3. Configure your preferences
# Edit config.json (schedule, courts, times)

# 4. Test the booking flow
python3 reserve_squash.py --book

# 5. Run the sniper!
python3 reserve_squash.py --snipe
```

---

## Setup

### Step 1: Install Python

Make sure you have Python 3.8+ installed:

```bash
python3 --version
```

If not installed, download from [python.org](https://www.python.org/downloads/)

### Step 2: Install Dependencies

```bash
pip install -r requirements.txt
playwright install chromium
```

### Step 3: Set Up Credentials

Edit the `.env` file with your gym login:

**Single user:**
```
GYM_USERNAME=your_username
GYM_PASSWORD=your_password
```

**Multiple users** (use with `"users"` array in config.json):
```
GYM_USER_1_USERNAME=first_user
GYM_USER_1_PASSWORD=first_password

GYM_USER_2_USERNAME=second_user
GYM_USER_2_PASSWORD=second_password
```

> **IMPORTANT:** Never share your `.env` file or commit it to git!

### Step 4: Configure Preferences

Edit `config.json` to set your club, schedule, and court preferences. See [Configuration](#configuration) below.

### Step 5: Test

```bash
# Inspect the gym website to verify selectors work
python3 reserve_squash.py --inspect

# Test the full booking flow
python3 reserve_squash.py --book
```

---

## Configuration

All preferences are in `config.json`.

### Club Settings

```json
{
  "club": {
    "name": "CLUBSPORT OF SAN RAMON",
    "login_url": "https://www.ourclublogin.com/login/500046"
  }
}
```

### Booking Settings

```json
{
  "booking": {
    "activity": "BOOK CSSR COURT-SQUASH",
    "duration": "SQUASH 60 MIN",
    "days_in_advance": 3
  }
}
```

### Court Preferences

Courts are tried in order (first = highest priority):

```json
{
  "courts": [
    "Squash Court 1",
    "Squash Court 2",
    "Squash Court 3"
  ]
}
```

### Weekly Schedule

Enable/disable specific days and set preferred times (in priority order):

```json
{
  "schedule": {
    "Monday": {
      "enabled": true,
      "times": ["7:00 PM", "6:00 PM", "8:00 PM"]
    },
    "Tuesday": {
      "enabled": false,
      "times": []
    }
  }
}
```

### Snipe Timing

```json
{
  "snipe": {
    "daemon_start_time": "23:59:00",
    "pre_login_seconds": 55,
    "pre_navigate_seconds": 15,
    "retry_attempts": 50,
    "retry_delay_ms": 1000
  }
}
```

| Setting | Description |
|---------|-------------|
| `daemon_start_time` | When the daemon triggers each night |
| `pre_login_seconds` | Log in this many seconds before midnight |
| `pre_navigate_seconds` | Navigate to target date this many seconds before midnight |
| `retry_attempts` | Max rapid booking attempts after midnight |
| `retry_delay_ms` | Delay between retry attempts |

### Browser Settings

```json
{
  "browser": {
    "headless": false,
    "slow_motion": 50,
    "timeout": 30000
  }
}
```

---

## Multi-User Setup

Run the sniper for multiple gym accounts simultaneously. Each user gets their own browser instance running in a separate thread.

### 1. Add users to config.json

```json
{
  "users": [
    {
      "id": 1,
      "name": "Alice"
    },
    {
      "id": 2,
      "name": "Bob"
    }
  ]
}
```

### 2. Add credentials to .env

The `id` field maps to the environment variable numbering:

```
GYM_USER_1_USERNAME=alice_username
GYM_USER_1_PASSWORD=alice_password

GYM_USER_2_USERNAME=bob_username
GYM_USER_2_PASSWORD=bob_password
```

### 3. Per-User Overrides (Optional)

Each user inherits the global `schedule`, `courts`, and `booking` settings by default. You can override any of these per user:

```json
{
  "users": [
    {
      "id": 1,
      "name": "Alice"
    },
    {
      "id": 2,
      "name": "Bob",
      "schedule": {
        "Monday": {"enabled": true, "times": ["8:00 AM", "9:00 AM"]},
        "Tuesday": {"enabled": false, "times": []},
        "Wednesday": {"enabled": true, "times": ["6:00 PM"]},
        "Thursday": {"enabled": false, "times": []},
        "Friday": {"enabled": false, "times": []},
        "Saturday": {"enabled": true, "times": ["10:00 AM", "11:00 AM"]},
        "Sunday": {"enabled": false, "times": []}
      },
      "courts": ["Squash Court 2", "Squash Court 3"],
      "booking": {
        "activity": "BOOK CSSR COURT-SQUASH",
        "duration": "SQUASH 60 MIN",
        "days_in_advance": 3
      }
    }
  ]
}
```

### How It Works

- All users log in and prepare simultaneously in parallel threads
- Each user has their own Playwright browser instance
- At midnight, all users fire booking attempts at the same time
- Screenshots are saved per user: `screenshots/Alice/`, `screenshots/Bob/`
- Log messages are prefixed: `[Alice] ...`, `[Bob] ...`
- A results summary is printed at the end

### Backward Compatibility

If the `"users"` key is absent from `config.json`, the script falls back to single-user mode using `GYM_USERNAME`/`GYM_PASSWORD` from `.env`.

---

## Usage

| Command | Description |
|---------|-------------|
| `--config` | Show current configuration and users |
| `--inspect` | View page elements (for debugging selectors) |
| `--book` | Test booking immediately (all users) |
| `--snipe` | Wait for midnight and book (all users) |
| `--daemon` | Run nightly auto-snipe (all users) |
| `--headless` | Hide browser windows |

### Examples

```bash
# Show configuration and all users
python3 reserve_squash.py --config

# Test that login and booking work (all users)
python3 reserve_squash.py --book

# Tonight's snipe (visible browsers)
python3 reserve_squash.py --snipe

# Tonight's snipe (hidden browsers)
python3 reserve_squash.py --snipe --headless

# Run forever, snipe every night
python3 reserve_squash.py --daemon --headless
```

---

## Troubleshooting

### "No users with valid credentials"

- **Multi-user mode:** Ensure `config.json` has a `"users"` array and `.env` has `GYM_USER_{id}_USERNAME`/`GYM_USER_{id}_PASSWORD` for each user
- **Single-user mode:** Remove `"users"` from `config.json` and set `GYM_USERNAME`/`GYM_PASSWORD` in `.env`

### Login fails

1. Run `--inspect` and check the page elements
2. Check `screenshots/{user}/error_login.png` to see what happened
3. Verify your credentials in `.env`

### Slot booking fails

1. Check `screenshots/{user}/` for step-by-step screenshots
2. Verify your `schedule` and `courts` settings in `config.json`
3. Check `logs/` for detailed error messages

### Headless mode doesn't work

Some websites detect headless browsers. Try running with the browser visible (remove `--headless`).

---

## Files

```
gym_sniper/
├── reserve_squash.py   # Main script
├── config.json         # All preferences (schedule, courts, snipe timing)
├── .env                # Credentials (never commit this)
├── requirements.txt    # Python dependencies
├── .gitignore          # Protects credentials from git
├── README.md           # This file
├── logs/               # Daily log files
└── screenshots/        # Debug screenshots (per-user subdirectories)
    ├── Alice/          # Screenshots for user Alice
    └── Bob/            # Screenshots for user Bob
```

---

## Security Notes

- Credentials are stored locally in `.env` (git-ignored)
- Never share your `.env` file
- Consider using unique passwords for gym accounts
- Screenshots may contain sensitive booking information

---

## Tips

1. **Test during the day** - Run `--book` to verify everything works before relying on midnight snipes
2. **Stable internet** - A reliable connection is crucial for split-second timing
3. **Reliable machine** - Use a desktop that won't sleep, or run on a server
4. **Start early** - Run `--snipe` a few minutes before midnight so it's ready and logged in
5. **Check logs** - If something fails, check `logs/` and `screenshots/` for clues
