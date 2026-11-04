#!/usr/bin/env python3
"""
Gym Squash Court Reservation Script - SNIPE MODE
=================================================
Configured for ClubSport San Ramon - Squash Courts
Slots open at midnight, 3 days in advance.

Configuration: Edit config.json to set your preferences

Usage:
    python3 reserve_squash.py --inspect     # See page elements
    python3 reserve_squash.py --book        # Test booking flow
    python3 reserve_squash.py --snipe       # Wait for midnight & book
    python3 reserve_squash.py --daemon      # Run nightly auto-snipe
"""

import os
import sys
import json
import argparse
import contextlib
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
import time

try:
    from playwright.sync_api import sync_playwright, Page, Browser, TimeoutError as PlaywrightTimeout
    from dotenv import load_dotenv
    import schedule
except ImportError as e:
    print(f"\n❌ Missing dependency: {e}")
    print("\n📦 Install dependencies with:")
    print("   pip install -r requirements.txt")
    print("   python3 -m playwright install chromium")
    sys.exit(1)

# Load environment variables from .env file
load_dotenv()

# ============================================================================
# LOAD CONFIGURATION
# ============================================================================

def load_config():
    """Load configuration from config.json file."""
    config_path = Path(__file__).parent / "config.json"
    
    if not config_path.exists():
        print(f"\n❌ Config file not found: {config_path}")
        print("   Please create config.json with your preferences.")
        sys.exit(1)
    
    with open(config_path, "r") as f:
        user_config = json.load(f)
    
    # Build the CONFIG dict from user config
    config = {
        # Credentials from .env
        "username": os.getenv("GYM_USERNAME", ""),
        "password": os.getenv("GYM_PASSWORD", ""),
        
        # Club settings
        "login_url": user_config["club"]["login_url"],
        "club_name": user_config["club"]["name"],
        
        # Booking settings
        "activity": user_config["booking"]["activity"],
        "duration": user_config["booking"]["duration"],
        "days_in_advance": user_config["booking"]["days_in_advance"],
        
        # Courts
        "courts": user_config["courts"],
        
        # Schedule (per-day configuration)
        "schedule": user_config["schedule"],
        
        # Snipe settings
        "snipe": user_config["snipe"],
        
        # Browser settings
        "headless": user_config["browser"]["headless"],
        "slow_motion": user_config["browser"]["slow_motion"],
        "timeout": user_config["browser"]["timeout"],
    }
    
    return config

def load_users(base_config: dict) -> list:
    """Load multi-user configurations from config.json 'users' array + .env credentials.

    Each user gets a fully merged config dict with their credentials and any
    per-user overrides for schedule, courts, and booking settings.

    Falls back to single-user mode if no 'users' key in config.
    """
    config_path = Path(__file__).parent / "config.json"
    with open(config_path, "r") as f:
        user_config = json.load(f)

    users_list = user_config.get("users", None)

    if not users_list:
        # Legacy single-user mode
        if not base_config["username"] or not base_config["password"]:
            return []
        return [{"name": "Default", "config": base_config}]

    users = []
    for user_entry in users_list:
        user_id = user_entry["id"]
        user_name = user_entry["name"]

        # Load credentials from .env: GYM_USER_{id}_USERNAME / GYM_USER_{id}_PASSWORD
        username = os.getenv(f"GYM_USER_{user_id}_USERNAME", "")
        password = os.getenv(f"GYM_USER_{user_id}_PASSWORD", "")

        if not username or not password:
            print(f"\n⚠ User '{user_name}' (id={user_id}): missing credentials in .env")
            print(f"   Set GYM_USER_{user_id}_USERNAME and GYM_USER_{user_id}_PASSWORD")
            continue

        # Start with a copy of the base config
        merged = {**base_config, "username": username, "password": password}

        # Apply per-user overrides if present
        if "schedule" in user_entry:
            merged["schedule"] = user_entry["schedule"]
        if "courts" in user_entry:
            merged["courts"] = user_entry["courts"]
        if "booking" in user_entry:
            merged["activity"] = user_entry["booking"].get("activity", merged["activity"])
            merged["duration"] = user_entry["booking"].get("duration", merged["duration"])
            merged["days_in_advance"] = user_entry["booking"].get("days_in_advance", merged["days_in_advance"])

        users.append({"name": user_name, "config": merged})

    return users


CONFIG = load_config()
USERS = load_users(CONFIG)

# ============================================================================
# LOGGING SETUP
# ============================================================================

Path("screenshots").mkdir(exist_ok=True)
Path("logs").mkdir(exist_ok=True)

log_filename = f"logs/gym_{datetime.now().strftime('%Y%m%d')}.log"
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(log_filename),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


def rotate_log_file():
    """Point the file handler at today's log (the daemon runs for weeks)."""
    global log_filename
    new_name = f"logs/gym_{datetime.now().strftime('%Y%m%d')}.log"
    if new_name == log_filename:
        return
    root = logging.getLogger()
    for h in list(root.handlers):
        if isinstance(h, logging.FileHandler):
            root.removeHandler(h)
            h.close()
    fh = logging.FileHandler(new_name)
    fh.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
    root.addHandler(fh)
    log_filename = new_name


def cleanup_old_files(days: int = 7, max_launchd_bytes: int = 1_000_000):
    """Delete logs/screenshots older than `days`; trim launchd's ever-growing logs."""
    cutoff = time.time() - days * 86400
    removed = 0
    for pattern in ("logs/gym_*.log", "logs/*.out", "screenshots/**/*"):
        for f in Path(".").glob(pattern):
            try:
                if f.is_file() and str(f) != log_filename and f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except OSError as e:
                logger.warning(f"   Could not remove {f}: {e}")
    # launchd keeps these open in append mode, so trim in place to the newest part
    for f in Path("logs").glob("launchd_*.log"):
        try:
            if f.stat().st_size > max_launchd_bytes:
                with open(f, "rb") as fh:
                    fh.seek(-max_launchd_bytes // 2, os.SEEK_END)
                    tail = fh.read()
                tail = tail[tail.find(b"\n") + 1:]
                with open(f, "r+b") as fh:
                    fh.truncate(0)
                    fh.write(tail)
                removed += 1
        except OSError as e:
            logger.warning(f"   Could not trim {f}: {e}")
    for d in sorted(Path("screenshots").glob("*/"), reverse=True):
        with contextlib.suppress(OSError):
            d.rmdir()  # only succeeds when empty
    if removed:
        logger.info(f"🧹 Cleaned up {removed} old log/screenshot file(s) (> {days} days)")

# ============================================================================
# MAIN AUTOMATION CLASS
# ============================================================================

class GymReservation:
    def __init__(self, config: dict, headless: bool = None, user_label: str = ""):
        self.config = config
        self.headless = headless if headless is not None else config.get("headless", False)
        self.browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self.playwright = None
        self.user_label = user_label
        self.log_prefix = f"[{user_label}] " if user_label else ""
        # Per-user screenshot directory
        if user_label:
            self.screenshot_dir = Path("screenshots") / user_label
        else:
            self.screenshot_dir = Path("screenshots")
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
    
    def __enter__(self):
        self.start()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()
    
    def start(self):
        """Initialize browser by launching real Chrome and connecting via CDP."""
        import subprocess as _sp
        self._chrome_proc = None
        self.playwright = sync_playwright().start()

        # Launch real Chrome with remote debugging and saved profile
        chrome_port = 9222
        user_data_dir = str(Path(__file__).parent / ".chrome-profile")
        chrome_args = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            f"--remote-debugging-port={chrome_port}",
            f"--user-data-dir={user_data_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1920,1080",
            "--start-maximized",
            "about:blank",
        ]
        self._chrome_proc = _sp.Popen(chrome_args, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)

        # Wait for Chrome to be ready, retry CDP connection
        cdp_url = f"http://127.0.0.1:{chrome_port}"
        for attempt in range(10):
            time.sleep(2)
            try:
                self.browser = self.playwright.chromium.connect_over_cdp(cdp_url)
                break
            except Exception as e:
                if attempt == 9:
                    raise RuntimeError(f"Chrome failed to start after 20s: {e}")
                logger.info(f"{self.log_prefix}⏳ Waiting for Chrome to start (attempt {attempt + 1}/10)...")
        self.context = self.browser.contexts[0]
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        self.page.set_default_timeout(self.config.get("timeout", 30000))
        self.api_headers = self.api_club_id = self.api_item_id = self.api_customer_id = None
        self.page.on("request", self._capture_api_request)
        logger.info(f"{self.log_prefix}✓ Browser started")

    def stop(self):
        """Clean up browser resources."""
        if self.browser:
            try:
                self.browser.close()
            except Exception:
                pass
        if self.playwright:
            self.playwright.stop()
        if getattr(self, '_chrome_proc', None):
            self._chrome_proc.terminate()
            try:
                self._chrome_proc.wait(timeout=5)
            except Exception:
                self._chrome_proc.kill()
        logger.info(f"{self.log_prefix}✓ Browser closed")
    
    def get_next_midnight(self) -> datetime:
        """Get the next midnight timestamp."""
        now = datetime.now()
        tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        return tomorrow
    
    def get_target_date(self, for_snipe: bool = False) -> datetime:
        """Get the date we're trying to book.
        
        Args:
            for_snipe: If True, calculates based on snipe timing (before/after midnight)
        
        Logic:
            - Before midnight (e.g., 11:59 PM): target = today + 4 days
            - After midnight (e.g., 12:01 AM): target = today + 3 days
            
        This is because slots open AT midnight, so:
            - At 11:59 PM on Feb 1, we're waiting for Feb 5 slots (Feb 1 + 4)
            - At 12:01 AM on Feb 2, Feb 5 slots are now open (Feb 2 + 3)
        """
        now = datetime.now()
        base_days = self.config.get("days_in_advance", 3)
        
        if for_snipe:
            # Before midnight: add extra day since we're targeting tomorrow's midnight
            if now.hour >= 12:  # PM hours (12:00 PM to 11:59 PM)
                return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=base_days + 1)
            else:  # AM hours (12:00 AM to 11:59 AM) - after midnight
                return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=base_days)
        else:
            # For regular booking, just use current date + days_in_advance
            return now + timedelta(days=base_days)
    
    def get_preferred_times_for_day(self, day_name: str) -> list:
        """Get the preferred times for a specific day from config."""
        schedule = self.config.get("schedule", {})
        day_config = schedule.get(day_name, {})
        return day_config.get("times", [])
    
    def is_day_enabled(self, day_name: str) -> bool:
        """Check if booking is enabled for a specific day."""
        schedule = self.config.get("schedule", {})
        day_config = schedule.get(day_name, {})
        return day_config.get("enabled", False)
    
    def wait_until(self, target_time: datetime, action_name: str = "target"):
        """Precision wait until a specific time."""
        while True:
            now = datetime.now()
            remaining = (target_time - now).total_seconds()

            if remaining <= 0:
                break

            if remaining > 60:
                logger.info(f"{self.log_prefix}⏳ {action_name}: {remaining:.0f}s remaining")
                time.sleep(30)
            elif remaining > 10:
                logger.info(f"{self.log_prefix}⏳ {action_name}: {remaining:.0f}s remaining")
                time.sleep(5)
            elif remaining > 1:
                logger.info(f"{self.log_prefix}⏳ {action_name}: {remaining:.1f}s remaining")
                time.sleep(0.5)
            else:
                while datetime.now() < target_time:
                    time.sleep(0.01)
                break

        logger.info(f"{self.log_prefix}✓ {action_name} time reached!")
    
    def login(self) -> bool:
        """Navigate to login page and authenticate."""
        try:
            logger.info(f"{self.log_prefix}🌐 Navigating to {self.config['login_url']}")
            self.page.goto(self.config['login_url'])
            self.page.wait_for_load_state("networkidle")
            time.sleep(2)

            # Wait for reCAPTCHA if present (site may or may not use it)
            try:
                self.page.wait_for_selector('iframe[src*="recaptcha"]', state='attached', timeout=5000)
                time.sleep(3)
                logger.info(f"{self.log_prefix}✓ reCAPTCHA detected and ready")
            except Exception:
                logger.info(f"{self.log_prefix}✓ No reCAPTCHA detected, proceeding")

            self.page.screenshot(path=str(self.screenshot_dir / "01_login_page.png"))

            # Click username field to trigger Chrome auto-fill
            self.page.click("input[name='username']")
            time.sleep(1)
            existing_user = self.page.input_value("input[name='username']")
            existing_pass = self.page.input_value("input[name='password']")

            if existing_user and existing_pass:
                logger.info(f"{self.log_prefix}🍪 Credentials auto-filled by Chrome ({existing_user})")
            else:
                # Clear and type username
                logger.info(f"{self.log_prefix}📝 Entering username...")
                self.page.fill("input[name='username']", "")
                self.page.type("input[name='username']", self.config["username"], delay=80)

                time.sleep(0.5)

                # Clear and type password
                logger.info(f"{self.log_prefix}📝 Entering password...")
                self.page.fill("input[name='password']", "")
                self.page.type("input[name='password']", self.config["password"], delay=80)

            self.page.screenshot(path=str(self.screenshot_dir / "02_credentials_entered.png"))

            time.sleep(1)

            # Click login
            logger.info(f"{self.log_prefix}🔐 Clicking login...")
            self.page.click("text=Login")

            self.page.wait_for_load_state("networkidle")
            time.sleep(2)

            self.page.screenshot(path=str(self.screenshot_dir / "03_after_login.png"))

            # Verify login success - check for /login/ path (not just "login" in domain)
            if "/home" in self.page.url or "/login/" not in self.page.url:
                logger.info(f"{self.log_prefix}✅ Login successful!")
                return True
            else:
                logger.error(f"{self.log_prefix}❌ Login failed - still on login page")
                return False

        except Exception as e:
            logger.error(f"{self.log_prefix}❌ Login error: {e}")
            self.page.screenshot(path=str(self.screenshot_dir / "error_login.png"))
            return False
    
    @contextlib.contextmanager
    def _expect_api(self, endpoint: str, timeout_ms: int = 10000):
        """Run the wrapped action and wait for the page's matching API response (instead of a fixed sleep).
        Falls back to a 1s pause if the response never shows up."""
        try:
            with self.page.expect_response(lambda r: endpoint in r.url, timeout=timeout_ms):
                yield
        except PlaywrightTimeout:
            logger.warning(f"{self.log_prefix}   No {endpoint} response seen, continuing")
            time.sleep(1)

    def open_booking_form(self) -> bool:
        """Click 'book appointment' button to open booking form."""
        try:
            logger.info(f"{self.log_prefix}📅 Opening booking form...")

            # Use the specific button class to avoid matching the nav menu item
            # The button has class 'at-widget-bookappointment'
            button_selector = "button.at-widget-bookappointment"

            try:
                self.page.wait_for_selector(button_selector, timeout=10000)
                with self._expect_api("GetBookableItemCategories"):
                    self.page.click(button_selector)
            except Exception:
                # Fallback: try clicking by text, but use the button specifically
                logger.info(f"{self.log_prefix}   Trying alternate selector...")
                with self._expect_api("GetBookableItemCategories"):
                    self.page.click("button:has-text('book appointment')")

            self.page.wait_for_selector("select[name='clubSelect']", timeout=15000)
            self.page.screenshot(path=str(self.screenshot_dir / "04_booking_form.png"))
            logger.info(f"{self.log_prefix}✓ Booking form opened")
            return True

        except Exception as e:
            logger.error(f"{self.log_prefix}❌ Could not open booking form: {e}")
            self.page.screenshot(path=str(self.screenshot_dir / "error_booking_form.png"))
            return False
    
    def fill_booking_form(self) -> bool:
        """Fill in the booking form dropdowns."""
        try:
            logger.info(f"{self.log_prefix}📋 Filling booking form...")

            # Select Club
            logger.info(f"{self.log_prefix}   Selecting club: {self.config['club_name']}")
            with self._expect_api("GetBookableItemCategories"):
                self.page.select_option("select[name='clubSelect']", label=self.config['club_name'])
            self.page.wait_for_selector(f"select[name='bookableItemCategory'] option:has-text('{self.config['activity']}')", state="attached")

            # Select Activity
            logger.info(f"{self.log_prefix}   Selecting activity: {self.config['activity']}")
            with self._expect_api("GetBookableItems"):
                self.page.select_option("select[name='bookableItemCategory']", label=self.config['activity'])
            self.page.wait_for_selector(f"select[name='bookableItem'] option:has-text('{self.config['duration']}')", state="attached")

            # Select Duration
            logger.info(f"{self.log_prefix}   Selecting duration: {self.config['duration']}")
            with self._expect_api("GetBookAvailability"):
                self.page.select_option("select[name='bookableItem']", label=self.config['duration'])
            self.page.wait_for_selector("button:has(i.fa-calendar)")

            self.page.screenshot(path=str(self.screenshot_dir / "05_form_filled.png"))
            logger.info(f"{self.log_prefix}✓ Booking form filled")
            return True

        except Exception as e:
            logger.error(f"{self.log_prefix}❌ Error filling form: {e}")
            self.page.screenshot(path=str(self.screenshot_dir / "error_form.png"))
            return False
    
    def navigate_to_date(self, target_date: datetime) -> bool:
        """Navigate to the target date using the date picker."""
        try:
            logger.info(f"{self.log_prefix}📅 Navigating to date: {target_date.strftime('%A, %B %d, %Y')}")

            # Wait for the date display to appear
            self.page.wait_for_selector("button:has(i.fa-calendar)")

            # Get current displayed date and calculate days to advance
            max_clicks = 10  # Safety limit
            clicks = 0

            while clicks < max_clicks:
                # Check current date displayed
                date_button = self.page.locator("button:has(i.fa-calendar)")
                date_text = date_button.text_content()
                logger.info(f"{self.log_prefix}   Current date shown: {date_text}")

                # Parse the displayed date
                # Format: "Wednesday, February 4, 2026"
                try:
                    # Extract just the date part after the icon
                    displayed_date_str = date_text.strip()
                    displayed_date = datetime.strptime(displayed_date_str, "%A, %B %d, %Y")

                    if displayed_date.date() >= target_date.date():
                        logger.info(f"{self.log_prefix}✓ Reached target date!")
                        break
                except ValueError:
                    logger.warning(f"{self.log_prefix}   Could not parse date: {date_text}")

                # Click next day button
                next_button = self.page.locator("button:has(i.fa-chevron-right)")
                next_button.click()
                # Wait for the shown date to change (wait_for_function is blocked by the site's CSP)
                for _ in range(60):
                    if date_button.text_content() != date_text:
                        break
                    time.sleep(0.05)
                clicks += 1

            self.page.screenshot(path=str(self.screenshot_dir / "06_date_selected.png"))
            return True

        except Exception as e:
            logger.error(f"{self.log_prefix}❌ Error navigating to date: {e}")
            self.page.screenshot(path=str(self.screenshot_dir / "error_date.png"))
            return False
    
    def find_and_click_time_slot(self, preferred_times: list, skip_slots: list = None) -> Optional[str]:
        """Find an available time slot and click it.

        Priority: For each time, try Court 1, then Court 2, then Court 3.
        Example: 6 PM Court 1 -> 6 PM Court 2 -> 6 PM Court 3 -> 7 PM Court 1 -> ...

        Args:
            preferred_times: List of times to try in order
            skip_slots: List of "time - court" strings to skip (already tried and failed)
        """
        try:
            if skip_slots is None:
                skip_slots = []

            logger.info(f"{self.log_prefix}🔍 Looking for available times: {preferred_times}")
            courts = self.config.get("courts", ["Squash Court 1", "Squash Court 2", "Squash Court 3"])
            logger.info(f"{self.log_prefix}   Courts priority: {courts}")
            if skip_slots:
                logger.info(f"{self.log_prefix}   Skipping failed slots: {skip_slots}")

            # Wait for time slots (or the "no availability" notice) to render
            try:
                self.page.wait_for_selector("button.at-timeSlot, div.alert-warning:has-text('no availability')", timeout=5000)
            except PlaywrightTimeout:
                pass

            # Check for "no availability" message first
            no_availability_selector = "div.alert-warning:has-text('no availability')"
            try:
                no_availability = self.page.locator(no_availability_selector)
                if no_availability.is_visible(timeout=1000):
                    logger.warning(f"{self.log_prefix}⚠ No availability for the selected day (booking not open yet)")
                    self.page.screenshot(path=str(self.screenshot_dir / "no_availability.png"))
                    return None
            except:
                pass  # No warning message, continue looking for slots

            # For each preferred time, try each court in order
            for time_slot in preferred_times:
                for court in courts:
                    slot_id = f"{time_slot} - {court}"

                    # Skip slots that already failed
                    if slot_id in skip_slots:
                        logger.info(f"{self.log_prefix}   {slot_id} - skipping (already tried)")
                        continue

                    try:
                        # Find the court section by its heading
                        # Case-insensitive: the site names Court 3 "Squash court 3"
                        court_section = self.page.locator(f"div.card-time-box:has(strong:text-matches('^\\s*{court}\\s*$', 'i'))")

                        if not court_section.is_visible(timeout=1000):
                            logger.info(f"{self.log_prefix}   {court} section not found")
                            continue

                        # Within this court section, find the time slot button
                        slot_button = court_section.locator(f"button.at-timeSlot:has-text('{time_slot}')")

                        if slot_button.is_visible(timeout=1000):
                            logger.info(f"{self.log_prefix}✓ Found: {time_slot} on {court}")
                            slot_button.click()
                            return slot_id
                        else:
                            logger.info(f"{self.log_prefix}   {time_slot} on {court} - not available")

                    except Exception:
                        logger.info(f"{self.log_prefix}   {time_slot} on {court} - not available")
                        continue

            logger.warning(f"{self.log_prefix}⚠ No preferred time slots available on any court")
            self.page.screenshot(path=str(self.screenshot_dir / "no_slots_available.png"))
            return None

        except Exception as e:
            logger.error(f"{self.log_prefix}❌ Error finding time slot: {e}")
            return None
    
    def confirm_booking(self) -> str:
        """Click the BOOK button in the confirmation dialog.

        Returns:
            'success' - booking confirmed
            'error' - booking failed, should try next slot
            'failure' - unexpected error
        """
        try:
            logger.info(f"{self.log_prefix}📋 Confirming booking...")

            # Wait for the swal2 confirmation dialog
            self.page.wait_for_selector(".swal2-popup button.swal2-confirm", timeout=5000)

            # Click the BOOK button (or OK if it's an error)
            confirm_button = self.page.locator("button.swal2-confirm")
            confirm_button.click()

            # Wait for the result dialog instead of a fixed sleep
            try:
                self.page.wait_for_selector(".swal2-icon-error, .swal2-icon-success", state="visible", timeout=10000)
            except PlaywrightTimeout:
                logger.warning(f"{self.log_prefix}   No result dialog after 10s")

            # Check if an error dialog appeared
            try:
                error_dialog = self.page.locator(".swal2-icon-error")
                if error_dialog.is_visible(timeout=2000):
                    logger.warning(f"{self.log_prefix}⚠ Booking error: 'An error occurred - please try again'")
                    self.page.screenshot(path=str(self.screenshot_dir / "booking_error.png"))

                    # Click OK to dismiss the error
                    ok_button = self.page.locator("button.swal2-confirm")
                    if ok_button.is_visible():
                        ok_button.click()
                        self.page.wait_for_selector(".swal2-popup", state="hidden", timeout=5000)

                    return "error"
            except:
                pass

            # Check for success - no error dialog means success
            self.page.screenshot(path=str(self.screenshot_dir / "09_booking_complete.png"))
            logger.info(f"{self.log_prefix}🎉 BOOKING CONFIRMED!")
            return "success"

        except Exception as e:
            logger.error(f"{self.log_prefix}❌ Error confirming booking: {e}")
            self.page.screenshot(path=str(self.screenshot_dir / "error_confirm.png"))
            return "failure"

    # ========================================================================
    # DIRECT API - the same JSON endpoints the booking page calls.
    # Requests run via fetch() inside the logged-in page, reusing the auth
    # headers captured from the page's own GetBookAvailability call.
    # ========================================================================

    def _capture_api_request(self, request):
        """Page request listener: remember auth headers and the booking item/club ids."""
        try:
            if "/api/Scheduling/GetBookAvailability" not in request.url:
                return
            headers = {k.lower(): v for k, v in request.headers.items()}
            if "authorization" not in headers:
                return
            body = json.loads(request.post_data or "{}")
            self.api_headers = {k: headers[k] for k in ("authorization", "x-customerid", "x-companyid") if k in headers}
            self.api_headers.update({"content-type": "application/json", "accept": "application/json, text/plain, */*"})
            self.api_club_id = body.get("ClubId")
            self.api_item_id = body.get("ItemId")
            self.api_customer_id = body.get("PrimaryCustomerId")
        except Exception:
            pass

    def recover_session(self) -> bool:
        """Get back to a logged-in booking form with fresh API headers.

        Tries a fresh tab first; if the browser itself is gone, restarts Chrome.
        """
        # Every recovery is a fresh login; cap them so the account doesn't look like it's being hammered
        snipe_config = self.config.get("snipe", {})
        max_recoveries = snipe_config.get("max_recoveries", 2)
        min_gap = timedelta(minutes=snipe_config.get("recovery_min_gap_minutes", 10))
        now = datetime.now()
        self._recoveries = getattr(self, "_recoveries", [])
        if len(self._recoveries) >= max_recoveries:
            logger.error(f"{self.log_prefix}❌ Recovery limit reached ({max_recoveries} re-logins), not logging in again")
            return False
        if self._recoveries and now - self._recoveries[-1] < min_gap:
            logger.warning(f"{self.log_prefix}   Last re-login was under {min_gap.seconds // 60} min ago, waiting before another")
            return False
        self._recoveries.append(now)

        self.api_headers = None
        for step in ("new tab", "restart browser"):
            try:
                logger.info(f"{self.log_prefix}🔧 Recovering session ({step})...")
                if step == "new tab":
                    old_page = self.page
                    self.page = self.context.new_page()
                    self.page.set_default_timeout(self.config.get("timeout", 30000))
                    self.page.on("request", self._capture_api_request)
                    try:
                        old_page.close(run_before_unload=False)
                    except Exception:
                        pass
                else:
                    self.stop()
                    self.start()
                if self.login() and self.open_booking_form() and self.fill_booking_form() and self.api_ready():
                    logger.info(f"{self.log_prefix}✓ Session recovered")
                    return True
            except Exception as e:
                logger.warning(f"{self.log_prefix}   Recovery ({step}) failed: {e}")
        return False

    def api_ready(self) -> bool:
        return bool(getattr(self, "api_headers", None) and self.api_item_id and self.api_customer_id)

    def api_post(self, path: str, payload: dict, timeout_ms: int = 8000) -> dict:
        # Uses Playwright's HTTP client (shares the browser context's cookies) rather than fetch() in the
        # tab, so a frozen or unresponsive page can't hang the call; the timeout is enforced either way.
        origin = "/".join(self.config["login_url"].split("/")[:3])
        resp = self.context.request.post(f"{origin}/{path}", data=json.dumps(payload),
                                         headers=self.api_headers, timeout=timeout_ms)
        text = resp.text()
        if resp.status != 200:
            raise RuntimeError(f"{path} returned HTTP {resp.status}: {text[:200]}")
        return json.loads(text) if text else {}

    def api_get_day_availability(self, target_date: datetime) -> list:
        """Return (start_datetime, court_book, all_selections, price) for every open slot on target_date."""
        day_start = target_date.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1) - timedelta(milliseconds=1)
        # Local wall-clock -> UTC ISO string, the format the page sends (e.g. 2026-11-02T08:00:00.000Z)
        to_utc = lambda d: datetime.utcfromtimestamp(d.timestamp()).strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"
        data = self.api_post("api/Scheduling/GetBookAvailability", {
            "ClubId": str(self.api_club_id), "PrimaryCustomerId": self.api_customer_id, "AdditionalCustomerIds": [],
            "ItemId": self.api_item_id, "JsonSelectedBook": "null",
            "StartDate": to_utc(day_start), "EndDate": to_utc(day_end),
        })
        price = data.get("Price", 0)
        slots = []
        for day in data.get("Availability") or []:
            for t in day.get("AvailableTimes") or []:
                start = t["StartDateTime"]
                if datetime.fromisoformat(start).date() != day_start.date():
                    continue
                selections = [b for group in t.get("PossibleBookSelections") or [] for b in group]
                for book in selections:
                    if book.get("IsAssignedResourceSelectable", True):
                        slots.append((start, book, selections, price))
        return slots

    def api_book(self, start: str, book: dict, selections: list, price) -> dict:
        # Mirrors bookAppointmentFromTimeslot(): the chosen court plus any non-selectable resources
        selected = []
        for b in [book] + [s for s in selections if not s.get("IsAssignedResourceSelectable", True)]:
            if not any(x["Id"] == b["Id"] for x in selected):
                selected.append(b)
        customer_id = self.api_customer_id
        return self.api_post("api/TransactionProcessing/BookAppointmentOnAccount", {
            "ClubId": int(self.api_club_id), "LoggedInCustomerId": customer_id, "PrimaryCustomerId": customer_id,
            "AdditionalCustomerIds": [], "AppointmentItemId": self.api_item_id, "SelectedBooks": selected,
            "PackageItemId": 0, "PackageQuantity": 0, "ChangeFeeId": 0, "StartDate": start,
            "UserDisplayedPayNowGrandTotal": price, "DisplayedAmountDueAtTimeOfService": 0, "CancellationAppointmentId": 0,
        }, timeout_ms=15000)

    def api_existing_booking(self, target_date: datetime) -> Optional[dict]:
        """Return our existing appointment for this item on target_date, if any."""
        day_start = target_date.replace(hour=0, minute=0, second=0, microsecond=0)
        to_utc = lambda d: datetime.utcfromtimestamp(d.timestamp()).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        appointments = self.api_post("api/Scheduling/GetAppointmentsSchedule", {
            "ClubId": int(self.api_club_id), "StartDate": to_utc(day_start), "EndDate": to_utc(day_start + timedelta(days=1)),
        })
        for appt in appointments or []:
            if (datetime.fromisoformat(appt["StartDateTime"]).date() == day_start.date()
                    and appt.get("ItemDescription") == self.config.get("duration")
                    and not appt.get("CancellationDateTime")):
                return appt
        return None

    def api_snipe(self, target_date: datetime, preferred_times: list, until: datetime,
                  burst_at: Optional[datetime] = None, idle_poll_ms: Optional[int] = None) -> Optional[str]:
        """Poll availability and book the best preferred slot the moment it appears.

        Polls every api_poll_interval_ms near `burst_at` (3s before to 30s after) and every
        api_idle_poll_ms otherwise, to keep request volume modest.
        Returns the booked "time - court" string, or None if nothing was booked before `until`.
        """
        snipe_config = self.config.get("snipe", {})
        fast_s = snipe_config.get("api_poll_interval_ms", 250) / 1000
        idle_s = (idle_poll_ms or snipe_config.get("api_idle_poll_ms", 1000)) / 1000
        burst_at = burst_at or datetime.now()
        poll_s = fast_s
        courts = [c.lower() for c in self.config.get("courts", [])]
        wanted = [(t, datetime.strptime(t.strip(), "%I:%M %p").time()) for t in preferred_times]
        failed = set()
        announced = False
        polls = 0
        exhausted_logged = False
        last_heartbeat = datetime.now()
        consecutive_failures = 0

        logger.info(f"{self.log_prefix}⚡ API mode: polling {target_date.strftime('%a %b %d')} until {until.strftime('%H:%M:%S')} "
                    f"(every {fast_s:.2f}s around {burst_at.strftime('%H:%M:%S')}, else {idle_s:.1f}s)")
        while datetime.now() < until:
            polls += 1
            in_burst = burst_at - timedelta(seconds=3) <= datetime.now() <= burst_at + timedelta(seconds=30)
            poll_s = fast_s if in_burst else idle_s
            try:
                slots = self.api_get_day_availability(target_date)
            except Exception as e:
                consecutive_failures += 1
                logger.warning(f"{self.log_prefix}   Availability request failed ({consecutive_failures} in a row): {e}")
                # Expired session, or repeated failures/timeouts (page or browser unresponsive): recover
                if "HTTP 401" in str(e) or "HTTP 403" in str(e) or consecutive_failures >= 3:
                    if self.recover_session():
                        consecutive_failures = 0
                    else:
                        if len(getattr(self, "_recoveries", [])) >= snipe_config.get("max_recoveries", 2):
                            logger.error(f"{self.log_prefix}❌ Giving up on API mode for tonight")
                            return None
                        logger.error(f"{self.log_prefix}❌ Recovery not possible yet, retrying in 60s")
                        time.sleep(60)
                        continue
                time.sleep(max(poll_s, 1))
                continue
            consecutive_failures = 0

            if not slots and (datetime.now() - last_heartbeat).total_seconds() >= 30:
                logger.info(f"{self.log_prefix}   ⏳ Still closed ({polls} polls so far)")
                last_heartbeat = datetime.now()

            if slots and not announced:
                logger.info(f"{self.log_prefix}📣 Target day is open as of {datetime.now().strftime('%H:%M:%S.%f')[:-3]} (poll {polls})")
                announced = True

            candidates = []
            for label, wanted_time in wanted:
                for court in courts:
                    for start, book, selections, price in slots:
                        if (datetime.fromisoformat(start).time() == wanted_time and book["Name"].lower() == court
                                and (start, book["Id"]) not in failed):
                            candidates.append((f"{label} - {book['Name']}", start, book, selections, price))

            for slot_id, start, book, selections, price in candidates:
                logger.info(f"{self.log_prefix}⚡ Booking {slot_id} via API...")
                try:
                    result = self.api_book(start, book, selections, price)
                except Exception as e:
                    # Ambiguous: the request may have gone through. Check before firing another booking.
                    logger.warning(f"{self.log_prefix}⚠ Booking request failed ({e}); checking whether it went through...")
                    try:
                        existing = self.api_existing_booking(target_date)
                    except Exception as e2:
                        logger.error(f"{self.log_prefix}❌ Could not verify ({e2}); stopping API mode to avoid a double booking")
                        return None
                    if existing:
                        logger.info(f"{self.log_prefix}🎉 BOOKING CONFIRMED via API (found appointment {existing['Id']})")
                        return slot_id
                    failed.add((start, book["Id"]))
                    continue
                if result.get("Success"):
                    logger.info(f"{self.log_prefix}🎉 BOOKING CONFIRMED via API (id {result.get('ResultId')})")
                    return slot_id
                logger.warning(f"{self.log_prefix}⚠ {slot_id} rejected: {result.get('Message')}")
                failed.add((start, book["Id"]))

            if announced and not candidates and not exhausted_logged:
                logger.info(f"{self.log_prefix}   Day is open but no preferred slots left, still watching for cancellations")
                exhausted_logged = True
            # Don't let an idle sleep run into the burst window
            until_burst = (burst_at - timedelta(seconds=3) - datetime.now()).total_seconds()
            time.sleep(min(poll_s, until_burst) if until_burst > 0 else poll_s)
        logger.info(f"{self.log_prefix}   API window ended after {polls} polls")
        return None
    
    def run_booking_attempt(self) -> bool:
        """Execute a complete booking attempt (immediate, for testing)."""
        try:
            target_date = self.get_target_date(for_snipe=False)
            target_day = target_date.strftime("%A")

            if not self.is_day_enabled(target_day):
                logger.info(f"{self.log_prefix}⚠ {target_day} is not enabled in config, skipping")
                return False

            # Get preferred times for this day
            preferred_times = self.get_preferred_times_for_day(target_day)
            if not preferred_times:
                logger.info(f"{self.log_prefix}⚠ No preferred times configured for {target_day}")
                return False

            logger.info(f"{self.log_prefix}📅 Attempting booking for {target_date.strftime('%A, %B %d, %Y')}")
            logger.info(f"{self.log_prefix}   Preferred times: {preferred_times}")

            if not self.login():
                return False

            if not self.open_booking_form():
                return False

            if not self.fill_booking_form():
                return False

            if not self.navigate_to_date(target_date):
                return False

            # Try slots, keeping track of failed ones
            failed_slots = []
            max_slot_attempts = 10  # Prevent infinite loop

            for _ in range(max_slot_attempts):
                slot = self.find_and_click_time_slot(preferred_times, skip_slots=failed_slots)
                if not slot:
                    logger.warning(f"{self.log_prefix}⚠ No more slots available to try")
                    return False

                result = self.confirm_booking()

                if result == "success":
                    logger.info(f"{self.log_prefix}🎉 Successfully booked: {slot}")
                    return True
                elif result == "error":
                    logger.warning(f"{self.log_prefix}⚠ Slot {slot} failed, trying next...")
                    failed_slots.append(slot)
                    time.sleep(1)
                    continue
                else:
                    logger.error(f"{self.log_prefix}❌ Unexpected failure during booking")
                    return False

            logger.error(f"{self.log_prefix}❌ Exhausted all slot attempts")
            return False

        except Exception as e:
            logger.error(f"{self.log_prefix}❌ Booking attempt failed: {e}")
            return False
    
    def snipe_booking(self) -> bool:
        """SNIPE MODE: Precision booking at exactly midnight."""
        snipe_config = self.config.get("snipe", {})
        pre_login = snipe_config.get("pre_login_seconds", 55)
        # Temporary earlier start (e.g. around the DST change) through a given date, inclusive
        early = snipe_config.get("early_start") or {}
        if early.get("until") and datetime.now().date() <= datetime.strptime(early["until"], "%Y-%m-%d").date():
            pre_login = early.get("pre_login_seconds", pre_login)
            logger.info(f"{self.log_prefix}⏰ Early start through {early['until']}: logging in {pre_login}s before midnight")
        pre_navigate = snipe_config.get("pre_navigate_seconds", 15)
        retry_attempts = snipe_config.get("retry_attempts", 5)
        retry_delay_ms = snipe_config.get("retry_delay_ms", 500)

        next_midnight = self.get_next_midnight()
        target_date = self.get_target_date(for_snipe=True)
        target_day = target_date.strftime("%A")

        now = datetime.now()
        days_in_advance = self.config.get("days_in_advance", 3)
        if now.hour >= 12:
            logger.info(f"{self.log_prefix}📅 Pre-midnight mode: today + {days_in_advance + 1} days = {target_date.strftime('%Y-%m-%d')}")
        else:
            logger.info(f"{self.log_prefix}📅 Post-midnight mode: today + {days_in_advance} days = {target_date.strftime('%Y-%m-%d')}")

        if not self.is_day_enabled(target_day):
            logger.info(f"{self.log_prefix}⚠ {target_day} is not enabled in config, skipping")
            return False

        # Get preferred times for this day
        preferred_times = self.get_preferred_times_for_day(target_day)
        if not preferred_times:
            logger.info(f"{self.log_prefix}⚠ No preferred times configured for {target_day}")
            return False

        login_time = next_midnight - timedelta(seconds=pre_login)
        navigate_time = next_midnight - timedelta(seconds=pre_navigate)

        logger.info(f"{self.log_prefix}" + "=" * 60)
        logger.info(f"{self.log_prefix}🎯 SNIPE MODE ACTIVATED")
        logger.info(f"{self.log_prefix}" + "=" * 60)
        logger.info(f"{self.log_prefix}   Target: {target_date.strftime('%A, %B %d, %Y')}")
        logger.info(f"{self.log_prefix}   Times:  {preferred_times}")
        logger.info(f"{self.log_prefix}   Courts: {self.config.get('courts', [])}")
        logger.info(f"{self.log_prefix}   Midnight: {next_midnight.strftime('%H:%M:%S')}")
        logger.info(f"{self.log_prefix}   Login at: {login_time.strftime('%H:%M:%S')}")
        logger.info(f"{self.log_prefix}" + "=" * 60)

        # Phase 1: Wait and login
        self.wait_until(login_time, "LOGIN")
        if not self.login():
            return False

        # Phase 2: Open booking form and fill it
        if not self.open_booking_form():
            return False

        if not self.fill_booking_form():
            return False

        # Phase 2b: Direct API - poll from now (the day can open before midnight) and book instantly.
        # Falls back to the UI flow below if the API path is unavailable or books nothing.
        if snipe_config.get("use_api", True) and self.api_ready():
            try:
                existing = self.api_existing_booking(target_date)
                if existing:
                    logger.info(f"{self.log_prefix}✓ Already booked {existing['StartDateTime']} on {existing.get('BookedResources')}, skipping")
                    return True
                api_until = next_midnight + timedelta(seconds=snipe_config.get("api_fast_seconds", 180))
                slot = self.api_snipe(target_date, preferred_times, until=api_until, burst_at=next_midnight)
                if not slot and not self.api_existing_booking(target_date):
                    # Day may be released late (e.g. around DST): keep watching via the API at a slower rate
                    slow_until = next_midnight + timedelta(hours=snipe_config.get("slow_poll_hours", 6))
                    logger.info(f"{self.log_prefix}🐢 Not open yet, API slow poll until {slow_until.strftime('%H:%M')}")
                    slot = self.api_snipe(target_date, preferred_times, until=slow_until, burst_at=next_midnight,
                                          idle_poll_ms=snipe_config.get("api_slow_poll_ms", 15000))
                if slot:
                    logger.info(f"{self.log_prefix}🎉 SUCCESS! Booked {target_date.strftime('%A %Y-%m-%d')} at {slot}")
                    return True
                if self.api_existing_booking(target_date):
                    logger.info(f"{self.log_prefix}✓ Found a booking for the target day, done")
                    return True
                logger.warning(f"{self.log_prefix}⚠ API mode booked nothing, falling back to UI flow")
            except Exception as e:
                logger.error(f"{self.log_prefix}❌ API mode error ({e}), falling back to UI flow", exc_info=True)
        else:
            logger.warning(f"{self.log_prefix}⚠ API headers not captured, using UI flow only")

        # Phase 3: Wait until closer to midnight, then navigate to date
        self.wait_until(navigate_time, "NAVIGATE")

        # Navigate to target date
        if not self.navigate_to_date(target_date):
            return False

        self.page.screenshot(path=str(self.screenshot_dir / "snipe_ready.png"))
        logger.info(f"{self.log_prefix}📸 In position, waiting for midnight...")

        # Phase 4: Wait for exact midnight
        self.wait_until(next_midnight, "🕛 MIDNIGHT")

        # Phase 5: Rapid booking attempts
        logger.info(f"{self.log_prefix}🚀 GO GO GO!")

        failed_slots = []  # Track slots that returned errors

        # After the fast midnight burst, keep polling slowly in case the club
        # releases the day late (seen Oct 29-30 2026: slots opened after 00:12)
        slow_poll_interval = snipe_config.get("slow_poll_interval_seconds", 60)
        slow_poll_deadline = next_midnight + timedelta(hours=snipe_config.get("slow_poll_hours", 6))
        slow_mode_logged = False

        attempt = 0
        while True:
            attempt += 1
            slow_mode = attempt > retry_attempts
            if slow_mode:
                if datetime.now() >= slow_poll_deadline:
                    break
                if not slow_mode_logged:
                    logger.info(f"{self.log_prefix}🐢 Fast attempts exhausted, polling every {slow_poll_interval}s until {slow_poll_deadline.strftime('%H:%M')}")
                    slow_mode_logged = True
                logger.info(f"{self.log_prefix}   Slow poll attempt {attempt - retry_attempts}")
            else:
                logger.info(f"{self.log_prefix}   Attempt {attempt}/{retry_attempts}")

            if attempt > 1:
                try:
                    # Refresh the page to get updated availability
                    logger.info(f"{self.log_prefix}   Refreshing page...")
                    self.page.reload()
                    self.page.wait_for_selector("select[name='clubSelect']", timeout=15000)
                    # Re-fill the form after reload; re-login if the session expired
                    if not self.fill_booking_form():
                        logger.info(f"{self.log_prefix}   Form fill failed, re-logging in...")
                        if not (self.login() and self.open_booking_form() and self.fill_booking_form()):
                            time.sleep(slow_poll_interval if slow_mode else retry_delay_ms / 1000)
                            continue
                    self.navigate_to_date(target_date)
                except Exception as e:
                    logger.warning(f"{self.log_prefix}   Refresh failed: {e}")
                    time.sleep(slow_poll_interval if slow_mode else retry_delay_ms / 1000)
                    continue

            # Check for "no availability" message - slots may not be open yet
            no_availability_selector = "div.alert-warning:has-text('no availability')"
            try:
                no_availability = self.page.locator(no_availability_selector)
                if no_availability.is_visible(timeout=1000):
                    logger.info(f"{self.log_prefix}   ⏳ Slots not open yet, waiting...")
                    time.sleep(slow_poll_interval if slow_mode else retry_delay_ms / 1000)
                    continue
            except:
                pass

            logger.info(f"{self.log_prefix}📣 Target day is open as of {datetime.now().strftime('%H:%M:%S')}")

            # Try to find and book a slot (skipping previously failed ones)
            slot = self.find_and_click_time_slot(preferred_times, skip_slots=failed_slots)

            if slot:
                result = self.confirm_booking()

                if result == "success":
                    logger.info(f"{self.log_prefix}🎉 SUCCESS! Booked {target_date.strftime('%A %Y-%m-%d')} at {slot}")
                    self.page.screenshot(path=str(self.screenshot_dir / "snipe_success.png"))
                    return True
                elif result == "error":
                    logger.warning(f"{self.log_prefix}⚠ Slot {slot} failed with error, trying next slot...")
                    failed_slots.append(slot)
                    # Don't count this as a full attempt - immediately try next slot
                    continue

            time.sleep(slow_poll_interval if slow_mode else retry_delay_ms / 1000)

        logger.error(f"{self.log_prefix}❌ Snipe failed - no slots secured")
        self.page.screenshot(path=str(self.screenshot_dir / "snipe_failed.png"))
        return False
    
    def inspect_page(self):
        """Interactive mode to help identify page elements."""
        logger.info("=" * 60)
        logger.info("🔍 INSPECT MODE")
        logger.info("=" * 60)

        self.page.goto(self.config['login_url'])
        self.page.wait_for_load_state("networkidle")
        time.sleep(3)

        logger.info(f"\n📍 Current URL: {self.page.url}")
        logger.info(f"📄 Page title: {self.page.title()}")

        with open("page_source.html", "w", encoding="utf-8") as f:
            f.write(self.page.content())
        logger.info("\n💾 Page source saved to: page_source.html")

        inputs = self.page.locator("input").all()
        logger.info(f"\n📝 INPUT FIELDS ({len(inputs)} found):")
        logger.info("-" * 40)
        for i, inp in enumerate(inputs):
            try:
                attrs = {
                    "type": inp.get_attribute("type") or "text",
                    "name": inp.get_attribute("name") or "",
                    "id": inp.get_attribute("id") or "",
                    "placeholder": inp.get_attribute("placeholder") or "",
                }
                logger.info(f"  {i+1}. type='{attrs['type']}' name='{attrs['name']}' id='{attrs['id']}' placeholder='{attrs['placeholder']}'")
            except:
                pass

        buttons = self.page.locator("button, input[type='submit']").all()
        logger.info(f"\n🔘 BUTTONS ({len(buttons)} found):")
        logger.info("-" * 40)
        for i, btn in enumerate(buttons):
            try:
                text = (btn.text_content() or btn.get_attribute("value") or "").strip()
                logger.info(f"  {i+1}. '{text}'")
            except:
                pass

        links = self.page.locator("a").all()
        logger.info(f"\n🔗 LINKS ({len(links)} found):")
        logger.info("-" * 40)
        for i, link in enumerate(links[:15]):
            try:
                text = (link.text_content() or "").strip()[:30]
                href = (link.get_attribute("href") or "")[:50]
                if text:
                    logger.info(f"  {i+1}. '{text}' -> {href}")
            except:
                pass

        self.page.screenshot(path=str(self.screenshot_dir / "inspect.png"))
        logger.info(f"\n📸 Screenshot saved to: {self.screenshot_dir / 'inspect.png'}")

        logger.info("\n" + "=" * 60)
        logger.info("Browser will stay open. Press Enter to close...")
        logger.info("=" * 60)
        input()


def run_multi_user(users: list, headless: bool, mode: str) -> dict:
    """Launch booking/snipe for all users concurrently using threads.

    Args:
        users: List of user dicts from load_users()
        headless: Whether to run browsers headless
        mode: 'snipe' or 'book'

    Returns:
        Dict of {user_name: bool} results
    """
    if len(users) == 1:
        # Single user - no threading needed
        user = users[0]
        with GymReservation(user["config"], headless=headless, user_label=user["name"]) as gym:
            if mode == "snipe":
                success = gym.snipe_booking()
            else:
                success = gym.run_booking_attempt()
        return {user["name"]: success}

    logger.info(f"👥 Launching {len(users)} users concurrently...")
    for u in users:
        logger.info(f"   - {u['name']}")

    results = {}
    lock = threading.Lock()

    def run_for_user(user):
        try:
            with GymReservation(user["config"], headless=headless, user_label=user["name"]) as gym:
                if mode == "snipe":
                    success = gym.snipe_booking()
                else:
                    success = gym.run_booking_attempt()
            with lock:
                results[user["name"]] = success
        except Exception as e:
            logger.error(f"[{user['name']}] ❌ Thread error: {e}")
            with lock:
                results[user["name"]] = False

    threads = []
    for user in users:
        t = threading.Thread(target=run_for_user, args=(user,), name=f"sniper-{user['name']}")
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    # Summary
    logger.info("=" * 60)
    logger.info("📊 RESULTS SUMMARY")
    logger.info("=" * 60)
    all_success = True
    for name, success in results.items():
        status = "✅ SUCCESS" if success else "❌ FAILED"
        logger.info(f"   {name}: {status}")
        if not success:
            all_success = False
    logger.info("=" * 60)

    return results


def run_scheduled_snipe():
    """Run a snipe attempt for all users (called by scheduler)."""
    rotate_log_file()
    logger.info("⏰ Scheduled snipe triggered")
    # Reload config in case it was changed
    global CONFIG, USERS
    CONFIG = load_config()
    USERS = load_users(CONFIG)
    cleanup_old_files(CONFIG.get("log_retention_days", 7))

    if not USERS:
        logger.error("❌ No users configured with valid credentials")
        return

    run_multi_user(USERS, headless=CONFIG.get("headless", False), mode="snipe")


def show_config():
    """Display current configuration."""
    print("\n" + "=" * 60)
    print("📋 CURRENT CONFIGURATION (from config.json)")
    print("=" * 60)
    print(f"\n🏢 Club: {CONFIG['club_name']}")
    print(f"🔗 URL:  {CONFIG['login_url']}")

    print(f"\n👥 Users: {len(USERS)} configured")
    print("-" * 40)
    for user in USERS:
        uc = user["config"]
        print(f"   - {user['name']} ({uc['username']})")

    print(f"\n🎾 Global Defaults:")
    print(f"   Activity: {CONFIG['activity']}")
    print(f"   Duration: {CONFIG['duration']}")
    print(f"   Days in advance: {CONFIG['days_in_advance']}")
    print(f"   Courts: {', '.join(CONFIG['courts'])}")

    for user in USERS:
        uc = user["config"]
        print(f"\n📆 Schedule for {user['name']}:")
        print("-" * 40)
        print(f"   Courts: {', '.join(uc['courts'])}")
        for day, settings in uc['schedule'].items():
            status = "✓" if settings['enabled'] else "✗"
            times = ", ".join(settings['times']) if settings['times'] else "None"
            print(f"   {status} {day}: {times}")

    print("\n" + "=" * 60)


def main():
    parser = argparse.ArgumentParser(
        description="🎾 ClubSport Squash Court Sniper (Multi-User)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 reserve_squash.py --config     # Show current config
  python3 reserve_squash.py --inspect    # See page elements
  python3 reserve_squash.py --book       # Test booking now (all users)
  python3 reserve_squash.py --snipe      # Wait for midnight & book (all users)
  python3 reserve_squash.py --daemon     # Run nightly auto-snipe (all users)
        """
    )
    parser.add_argument("--config", action="store_true", help="Show current configuration")
    parser.add_argument("--inspect", action="store_true", help="Inspect page elements")
    parser.add_argument("--book", action="store_true", help="Attempt booking now (all users)")
    parser.add_argument("--snipe", action="store_true", help="Wait for midnight & book (all users)")
    parser.add_argument("--daemon", action="store_true", help="Run nightly auto-snipe (all users)")
    parser.add_argument("--headless", action="store_true", help="Hide browser window")
    args = parser.parse_args()

    if args.config:
        show_config()
        return

    # Check that we have at least one user with credentials
    if not USERS:
        print("\n" + "=" * 60)
        print("❌ NO USERS WITH VALID CREDENTIALS")
        print("=" * 60)
        print("\nOption 1 (Multi-user): Add a 'users' array to config.json and set")
        print("  GYM_USER_{id}_USERNAME / GYM_USER_{id}_PASSWORD in .env")
        print("\nOption 2 (Single-user): Remove 'users' from config.json and set")
        print("  GYM_USERNAME / GYM_PASSWORD in .env")
        print("\n" + "=" * 60)
        sys.exit(1)

    if args.inspect:
        # Inspect stays single-user (interactive debug tool) — uses first user
        first_user = USERS[0]
        with GymReservation(first_user["config"], headless=False, user_label=first_user["name"]) as gym:
            gym.inspect_page()

    elif args.snipe:
        logger.info(f"🎯 Starting SNIPE mode for {len(USERS)} user(s)...")
        now = datetime.now()
        days_in_advance = CONFIG.get("days_in_advance", 3)
        if now.hour >= 12:
            target = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days_in_advance + 1)
            logger.info(f"   Pre-midnight: will book for {target.strftime('%A, %B %d, %Y')} (today + {days_in_advance + 1})")
        else:
            target = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days_in_advance)
            logger.info(f"   Post-midnight: will book for {target.strftime('%A, %B %d, %Y')} (today + {days_in_advance})")

        results = run_multi_user(USERS, headless=args.headless, mode="snipe")
        all_success = all(results.values())
        sys.exit(0 if all_success else 1)

    elif args.book:
        logger.info(f"📅 Testing booking flow for {len(USERS)} user(s)...")
        results = run_multi_user(USERS, headless=args.headless, mode="book")
        all_success = all(results.values())
        sys.exit(0 if all_success else 1)

    elif args.daemon:
        daemon_time = CONFIG["snipe"].get("daemon_start_time", "23:59:00")
        logger.info(f"🤖 Starting DAEMON mode (nightly snipe at {daemon_time}) for {len(USERS)} user(s)")
        cleanup_old_files(CONFIG.get("log_retention_days", 7))
        schedule.every().day.at(daemon_time).do(run_scheduled_snipe)

        days_in_advance = CONFIG.get("days_in_advance", 3)
        logger.info(f"   Booking logic: pre-midnight = today + {days_in_advance + 1} days, post-midnight = today + {days_in_advance} days")
        logger.info("   Press Ctrl+C to stop")

        # Show current config
        show_config()

        try:
            while True:
                try:
                    schedule.run_pending()
                except Exception as e:
                    logger.error(f"Scheduled task failed: {e}", exc_info=True)
                time.sleep(1)
        except KeyboardInterrupt:
            logger.info("Daemon stopped")

    else:
        parser.print_help()


if __name__ == "__main__":
    main()