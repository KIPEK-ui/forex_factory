# src/forexfactory/scraper.py

import time
import re
import logging
import pandas as pd
from datetime import datetime, timedelta
from dateutil.tz import gettz
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.remote_connection import RemoteConnection
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
    ElementClickInterceptedException,
    StaleElementReferenceException
)
from webdriver_manager.chrome import ChromeDriverManager

from .csv_util import ensure_csv_header, read_existing_data, write_data_to_csv, merge_new_data
from .detail_parser import parse_detail_table, detail_data_to_string

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)


def get_day_from_day_breaker(row, fallback: datetime, tzname: str):
    """
    Parse a day-breaker row to extract the day, month, and year.
    Example text: "Sun Jan 5"
    
    Args:
        row: Selenium WebElement for the day-breaker row
        fallback: Fallback datetime to infer the year (and handle month edge cases)
        tzname: Timezone name string
    
    Returns:
        datetime object with the parsed date and fallback time, or None if parsing fails
    """
    try:
        # Extract the day-breaker cell text
        day_breaker_cell = row.find_element(By.XPATH, './/td[contains(@class,"calendar__date")]')
        text = day_breaker_cell.text.strip()
        
        # Expected format: "Sun Jan 5" or similar (day_name month_name day_num)
        # Extract month and day using regex
        m = re.match(r'[A-Za-z]+\s+([A-Za-z]+)\s+(\d+)', text)
        if not m:
            logger.debug(f"Could not parse day-breaker text: {text}")
            return None
        
        month_str = m.group(1)
        day_num = int(m.group(2))
        
        # Map month name to number
        month_map = {
            'jan': 1, 'january': 1,
            'feb': 2, 'february': 2,
            'mar': 3, 'march': 3,
            'apr': 4, 'april': 4,
            'may': 5,
            'jun': 6, 'june': 6,
            'jul': 7, 'july': 7,
            'aug': 8, 'august': 8,
            'sep': 9, 'september': 9,
            'oct': 10, 'october': 10,
            'nov': 11, 'november': 11,
            'dec': 12, 'december': 12,
        }
        month_num = month_map.get(month_str.lower())
        if not month_num:
            logger.debug(f"Unknown month: {month_str}")
            return None
        
        # Infer year from fallback; handle year rollover edge cases
        year = fallback.year
        # If the parsed month/day is significantly before fallback month/day,
        # assume we've rolled into the next year
        fallback_month = fallback.month
        fallback_day = fallback.day
        if (month_num, day_num) < (fallback_month, fallback_day):
            # If we're past mid-year and parsing an earlier month, likely next year
            if fallback_month > 6 and month_num < 6:
                year += 1
        
        tz = gettz(tzname)
        result = datetime(year, month_num, day_num, 0, 0, 0, tzinfo=tz)
        logger.debug(f"Parsed day-breaker: {text} -> {result.date()}")
        return result
    except Exception as e:
        logger.debug(f"Exception parsing day-breaker: {e}")
        return None


def parse_calendar_day(driver, the_date: datetime, scrape_details=False, existing_df=None, tzname: str = "UTC") -> pd.DataFrame:
    """
    Scrape data for a single day (the_date) and return a DataFrame with columns:
      DateTime, Currency, Impact, Event, Actual, Forecast, Previous, Detail
    If scrape_details is False, skip detail parsing.

    Before fetching detail data from the Internet, this function checks if the record
    already exists (using existing_df) with a non-empty "Detail" field.
    """
    date_str = the_date.strftime('%b%d.%Y').lower()
    url = f"https://www.forexfactory.com/calendar?day={date_str}"
    logger.info(f"Scraping URL: {url}")
    driver.get(url)
    # Allow a short warm-up for page scripts to begin loading
    time.sleep(0.8)

    try:
        WebDriverWait(driver, 15).until(
            EC.visibility_of_element_located((By.XPATH, '//table[contains(@class,"calendar__table")]'))
        )
    except TimeoutException:
        logger.warning(f"Page did not load for day={the_date.date()}")
        return pd.DataFrame(
            columns=["DateTime", "Currency", "Impact", "Event", "Actual", "Forecast", "Previous", "Detail"])

    rows = driver.find_elements(By.XPATH, '//tr[contains(@class,"calendar__row")]')
    logger.info(f"Found {len(rows)} calendar rows for {date_str}")
    data_list = []
    current_day = the_date

    for row in rows:
        row_class = row.get_attribute("class")
        
        # Handle day-breaker rows to track day changes within the page
        if "day-breaker" in row_class:
            parsed_day = get_day_from_day_breaker(row, current_day, tzname)
            if parsed_day:
                current_day = parsed_day
                logger.info(f"Day-breaker detected: updated current_day to {current_day.date()}")
            continue
        
        if "no-event" in row_class:
            continue

        # Parse the basic cells
        try:
            time_el = row.find_element(By.XPATH, './/td[contains(@class,"calendar__time")]')
            currency_el = row.find_element(By.XPATH, './/td[contains(@class,"calendar__currency")]')
            impact_el = row.find_element(By.XPATH, './/td[contains(@class,"calendar__impact")]')
            event_el = row.find_element(By.XPATH, './/td[contains(@class,"calendar__event")]')
            actual_el = row.find_element(By.XPATH, './/td[contains(@class,"calendar__actual")]')
            forecast_el = row.find_element(By.XPATH, './/td[contains(@class,"calendar__forecast")]')
            previous_el = row.find_element(By.XPATH, './/td[contains(@class,"calendar__previous")]')
        except NoSuchElementException:
            continue

        time_text = time_el.text.strip()
        currency_text = currency_el.text.strip()

        # Get impact text
        impact_text = ""
        try:
            impact_span = impact_el.find_element(By.XPATH, './/span')
            impact_text = impact_span.get_attribute("title") or ""
        except Exception:
            impact_text = impact_el.text.strip()

        event_text = event_el.text.strip()
        actual_text = actual_el.text.strip()
        forecast_text = forecast_el.text.strip()
        previous_text = previous_el.text.strip()

        # Determine event time based on text
        event_dt = current_day
        time_lower = time_text.lower()
        if "day" in time_lower:
            event_dt = event_dt.replace(hour=23, minute=59, second=59)
        elif "data" in time_lower:
            event_dt = event_dt.replace(hour=0, minute=0, second=1)
        else:
            m = re.match(r'(\d{1,2}):(\d{2})(am|pm)', time_lower)
            if m:
                hh = int(m.group(1))
                mm = int(m.group(2))
                ampm = m.group(3)
                if ampm == 'pm' and hh < 12:
                    hh += 12
                if ampm == 'am' and hh == 12:
                    hh = 0
                event_dt = event_dt.replace(hour=hh, minute=mm, second=0)

        # Compute a unique key for the event using DateTime, Currency, and Event
        unique_key = f"{event_dt.isoformat()}_{currency_text}_{event_text}"

        # Initialize detail string
        detail_str = ""
        if scrape_details:
            # If an existing CSV DataFrame is provided, check if this record exists and has detail.
            if existing_df is not None:
                matched = existing_df[
                    (existing_df["DateTime"] == event_dt.isoformat()) &
                    (existing_df["Currency"].str.strip() == currency_text) &
                    (existing_df["Event"].str.strip() == event_text)
                    ]
                if not matched.empty:
                    existing_detail = str(matched.iloc[0]["Detail"]).strip() if pd.notnull(
                        matched.iloc[0]["Detail"]) else ""
                    if existing_detail:
                        detail_str = existing_detail

            # If detail_str is still empty, then fetch detail from the Internet.
            if not detail_str:
                # Robust detail opening: retry on stale/intercepted element and timeouts
                # Max 5 seconds total per event to prevent hanging on problematic rows
                click_attempts = 2
                detail_timeout = 3  # seconds per attempt
                for attempt in range(click_attempts):
                    try:
                        logger.debug(f"Fetching detail for {event_text} (attempt {attempt+1}/{click_attempts})")
                        open_link = row.find_element(By.XPATH, './/td[contains(@class,"calendar__detail")]/a')
                        # Ensure element is in view before clicking
                        driver.execute_script("arguments[0].scrollIntoView({behavior:'auto',block:'center'});", open_link)
                        time.sleep(0.3)
                        try:
                            open_link.click()
                        except ElementClickInterceptedException:
                            logger.debug("Click intercepted, attempting small scroll and retry...")
                            driver.execute_script("window.scrollBy(0, -80);")
                            time.sleep(0.2)
                            open_link.click()

                        # Wait for the detail row to appear (shorter timeout to prevent hanging)
                        WebDriverWait(driver, detail_timeout).until(
                            EC.visibility_of_element_located((By.XPATH, '//tr[contains(@class,"calendar__details--detail")]'))
                        )
                        detail_data = parse_detail_table(driver)
                        detail_str = detail_data_to_string(detail_data)
                        try:
                            close_link = row.find_element(By.XPATH, './/a[@title="Close Detail"]')
                            close_link.click()
                        except Exception:
                            pass
                        logger.debug(f"Detail fetched successfully for {event_text}")
                        break
                    except (StaleElementReferenceException, ElementClickInterceptedException) as e:
                        logger.debug("Stale/intercepted element when opening detail (attempt %s): %s", attempt+1, e)
                        time.sleep(0.3)
                        continue
                    except TimeoutException as e:
                        logger.debug("Timeout waiting for detail after click (attempt %s); skipping details for this event", attempt+1)
                        break
                    except Exception as e:
                        logger.debug("Exception while fetching detail: %s", e, exc_info=True)
                        break

        data_list.append({
            "DateTime": event_dt.isoformat(),
            "Currency": currency_text,
            "Impact": impact_text,
            "Event": event_text,
            "Actual": actual_text,
            "Forecast": forecast_text,
            "Previous": previous_text,
            "Detail": detail_str
        })

    logger.info(f"Parsed {len(data_list)} events for {date_str}")
    return pd.DataFrame(data_list)


def scrape_day(driver, the_date: datetime, existing_df: pd.DataFrame, scrape_details=False, tzname: str = "UTC") -> pd.DataFrame:
    """
    Re-scrape a single day, using existing_df to check for already-saved details.
    """
    df_day_new = parse_calendar_day(driver, the_date, scrape_details=scrape_details, existing_df=existing_df, tzname=tzname)
    return df_day_new


def scrape_range_pandas(from_date: datetime, to_date: datetime, output_csv: str, tzname="Asia/Tehran",
                        scrape_details=False):
    from .csv_util import ensure_csv_header, read_existing_data, merge_new_data, write_data_to_csv

    ensure_csv_header(output_csv)
    existing_df = read_existing_data(output_csv)

    chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    options = Options()
    options.binary_location = chrome_path
    options.add_argument("--start-maximized")
    # Increase Selenium remote connection timeout (prevents urllib3 ReadTimeoutError on slow commands)
    try:
        RemoteConnection.set_timeout(300)  # seconds
    except Exception:
        # If API not available for some Selenium versions, ignore and proceed
        logger.debug("Could not set RemoteConnection timeout; continuing with defaults.")
    # Enable chromedriver logging for diagnostics (saved to project root)
    service = Service(ChromeDriverManager().install(), log_path="chromedriver.log")
    driver = webdriver.Chrome(service=service, options=options)
    # Driver-level timeouts to avoid long blocking operations
    try:
        driver.set_page_load_timeout(60)
    except Exception:
        pass
    try:
        driver.set_script_timeout(60)
    except Exception:
        pass
    # Small implicit wait for element lookups
    try:
        driver.implicitly_wait(5)
    except Exception:
        pass
    driver.set_window_size(1400, 1000)

    total_new = 0
    day_count = (to_date - from_date).days + 1
    logger.info(f"Scraping from {from_date.date()} to {to_date.date()} for {day_count} days.")

    try:
        current_day = from_date
        while current_day <= to_date:
            logger.info(f"Scraping day {current_day.strftime('%Y-%m-%d')}...")
            df_new = scrape_day(driver, current_day, existing_df, scrape_details=scrape_details, tzname=tzname)

            if not df_new.empty:
                merged_df = merge_new_data(existing_df, df_new)
                new_rows = len(merged_df) - len(existing_df)
                if new_rows > 0:
                    logger.info(f"Added/Updated {new_rows} rows for {current_day.date()}")
                existing_df = merged_df
                total_new += new_rows

                # Save updated data to CSV after processing the day's data.
                write_data_to_csv(existing_df, output_csv)

            else:
                logger.info(f"No events parsed for {current_day.date()}")

            # Reset driver state between days to avoid DOM/session persistence issues
            try:
                driver.delete_all_cookies()
                driver.get('about:blank')
                time.sleep(0.3)
            except Exception:
                pass

            current_day += timedelta(days=1)
    finally:
        if driver:
            try:
                driver.quit()
                logger.info("Chrome WebDriver closed successfully.")
            except OSError as ose:
                # Ignore specific OSError during final cleanup (e.g., WinError 6)
                logger.debug(f"Ignored OSError during WebDriver quit: {ose}")
            except Exception as e:
                logger.error(f"Error closing WebDriver: {e}")
            finally:
                driver = None

    # Final save (if needed)
    write_data_to_csv(existing_df, output_csv)
    logger.info(f"Done. Total new/updated rows: {total_new}")
