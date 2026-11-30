"""Minimal OJP 2.0 client for stop events and name-based place search.

Compared to CalculateBufferTimes/scripts/helpers, this client
- reuses one HTTP session (keep-alive),
- handles retries, HTTP 429 and 403 in one place,
- parses trip identity (JourneyRef, OperatingDayRef), LineRef, direction, mode and the
  previous / onward calls of each stop event.
"""
import os
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from xml.sax.saxutils import escape

import requests

from .refs import to_stop_place_ref

NS = {"ojp": "http://www.vdv.de/ojp", "siri": "http://www.siri.org.uk/siri"}


class MissingTokenError(Exception):
    """No OJP access token configured."""


class AuthAccessDeniedError(Exception):
    """The API returned HTTP 403."""


class OJPRequestError(Exception):
    """A request failed after all retries."""


def _text(element, path):
    if element is None:
        return None
    found = element.find(path, NS)
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _timestamp(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _utc_string(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_call(call_at_stop):
    stop_ref = _text(call_at_stop, "siri:StopPointRef")
    return {
        "stop_ref": stop_ref,
        "stop_place_ref": to_stop_place_ref(stop_ref),
        "stop_name": _text(call_at_stop, "ojp:StopPointName/ojp:Text"),
        "arr_time": _timestamp(_text(call_at_stop, "ojp:ServiceArrival/ojp:TimetabledTime")),
        "dep_time": _timestamp(_text(call_at_stop, "ojp:ServiceDeparture/ojp:TimetabledTime")),
        "order": _int(_text(call_at_stop, "ojp:Order")),
        "quay": _text(call_at_stop, "ojp:PlannedQuay/ojp:Text"),
    }


def _sorted_calls(stop_event, tag):
    calls = [
        _parse_call(call)
        for call in stop_event.findall(f"ojp:{tag}/ojp:CallAtStop", NS)
    ]
    return sorted(calls, key=lambda c: (c["order"] is None, c["order"] or 0))


class OJPClient:
    def __init__(
        self,
        token=None,
        endpoint="https://odpch-api.clients.liip.ch/ojp20-beta",
        requestor_ref="Wait4Me",
        timeout=60,
        max_retries=3,
        retry_delay=2,
        rate_limit_wait=30,
        request_pause=0.02,
    ):
        self.token = token or os.environ.get("OJP_ACCESS_TOKEN")
        if not self.token:
            raise MissingTokenError(
                "Missing OJP_ACCESS_TOKEN. Set it in UseCaseAnalysis/.env or the environment."
            )
        self.endpoint = endpoint
        self.requestor_ref = requestor_ref
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.rate_limit_wait = rate_limit_wait
        self.request_pause = request_pause
        self.request_count = 0
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "text/xml; charset=utf-8",
            }
        )

    # ----------------------------------------------------------------------------------
    # HTTP
    # ----------------------------------------------------------------------------------
    def _post(self, payload):
        last_error = None
        for attempt in range(self.max_retries):
            try:
                response = self.session.post(
                    self.endpoint, data=payload.encode("utf-8"), timeout=self.timeout
                )
                self.request_count += 1
            except requests.RequestException as e:
                last_error = e
            else:
                if response.status_code == 200:
                    time.sleep(self.request_pause)
                    return response.content
                if response.status_code == 403:
                    raise AuthAccessDeniedError(f"HTTP 403: {response.text[:300]}")
                if response.status_code == 429:
                    time.sleep(self.rate_limit_wait)
                    last_error = OJPRequestError("HTTP 429 (rate limited)")
                    continue
                last_error = OJPRequestError(
                    f"HTTP {response.status_code}: {response.text[:300]}"
                )

            if attempt < self.max_retries - 1:
                time.sleep(self.retry_delay * (2 ** attempt))

        raise OJPRequestError(f"Request failed after {self.max_retries} attempts: {last_error}")

    def _envelope(self, inner):
        now = _utc_string(datetime.now(timezone.utc))
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<OJP xmlns="http://www.vdv.de/ojp" xmlns:siri="http://www.siri.org.uk/siri" version="2.0">
  <OJPRequest>
    <siri:ServiceRequest>
      <siri:RequestTimestamp>{now}</siri:RequestTimestamp>
      <siri:RequestorRef>{escape(self.requestor_ref)}</siri:RequestorRef>
      {inner.replace("{now}", now)}
    </siri:ServiceRequest>
  </OJPRequest>
</OJP>"""

    # ----------------------------------------------------------------------------------
    # Stop events
    # ----------------------------------------------------------------------------------
    def stop_events(self, stop_ref, event_type, dep_arr_time, number_of_results=50, onward_calls_kept=10):
        """Return parsed stop events (arrivals or departures) at or after ``dep_arr_time``."""
        assert event_type in ("arrival", "departure")
        inner = f"""<OJPStopEventRequest>
        <siri:RequestTimestamp>{{now}}</siri:RequestTimestamp>
        <Location>
          <PlaceRef><siri:StopPointRef>{escape(str(stop_ref))}</siri:StopPointRef></PlaceRef>
          <DepArrTime>{_utc_string(dep_arr_time)}</DepArrTime>
        </Location>
        <Params>
          <NumberOfResults>{number_of_results}</NumberOfResults>
          <StopEventType>{event_type}</StopEventType>
          <IncludePreviousCalls>true</IncludePreviousCalls>
          <IncludeOnwardCalls>true</IncludeOnwardCalls>
          <UseRealtimeData>none</UseRealtimeData>
        </Params>
      </OJPStopEventRequest>"""
        content = self._post(self._envelope(inner))
        return self._parse_stop_events(content, str(stop_ref), event_type, onward_calls_kept)

    def _parse_stop_events(self, content, queried_ref, event_type, onward_calls_kept):
        try:
            root = ET.fromstring(content)
        except ET.ParseError as e:
            raise OJPRequestError(f"Could not parse XML: {e}")

        time_tag = "arr_time" if event_type == "arrival" else "dep_time"
        events = []
        for stop_event in root.iterfind(".//ojp:StopEventResult/ojp:StopEvent", NS):
            this_el = stop_event.find("ojp:ThisCall/ojp:CallAtStop", NS)
            if this_el is None:
                continue
            this_call = _parse_call(this_el)
            event_time = this_call[time_tag]
            if event_time is None:
                continue

            service = stop_event.find("ojp:Service", NS)
            mode = service.find("ojp:Mode", NS) if service is not None else None
            submode = None
            if mode is not None:
                for child in mode:
                    if child.tag.endswith("Submode") and child.text:
                        submode = child.text.strip()
                        break

            previous_calls = _sorted_calls(stop_event, "PreviousCall")
            onward_calls = _sorted_calls(stop_event, "OnwardCall")
            prev_call = previous_calls[-1] if previous_calls else None
            next_call = onward_calls[0] if onward_calls else None

            events.append(
                {
                    "queried_ref": queried_ref,
                    "event_type": event_type,
                    "event_time": event_time,
                    "operating_day_ref": _text(service, "ojp:OperatingDayRef"),
                    "journey_ref": _text(service, "ojp:JourneyRef"),
                    "line_ref": _text(service, "siri:LineRef"),
                    "line_name": _text(service, "ojp:PublishedServiceName/ojp:Text"),
                    "public_code": _text(service, "ojp:PublicCode"),
                    "direction_ref": _text(service, "siri:DirectionRef"),
                    "mode": _text(mode, "ojp:PtMode"),
                    "submode": submode,
                    "product_category": _text(service, "ojp:ProductCategory/ojp:ShortName/ojp:Text"),
                    "train_number": _text(service, "ojp:TrainNumber"),
                    "operator_ref": _text(service, "siri:OperatorRef"),
                    "origin_text": _text(service, "ojp:OriginText/ojp:Text"),
                    "destination_text": _text(service, "ojp:DestinationText/ojp:Text"),
                    "stop_ref": this_call["stop_ref"],
                    "stop_place_ref": this_call["stop_place_ref"],
                    "stop_name": this_call["stop_name"],
                    "planned_quay": this_call["quay"],
                    "call_order": this_call["order"],
                    "this_arr_time": this_call["arr_time"],
                    "this_dep_time": this_call["dep_time"],
                    "prev_stop_place_ref": prev_call["stop_place_ref"] if prev_call else None,
                    "prev_stop_name": prev_call["stop_name"] if prev_call else None,
                    "next_stop_place_ref": next_call["stop_place_ref"] if next_call else None,
                    "next_stop_name": next_call["stop_name"] if next_call else None,
                    "onward_calls": (
                        [
                            {
                                "seq": i + 1,
                                "stop_place_ref": c["stop_place_ref"],
                                "stop_name": c["stop_name"],
                                "arr_time": c["arr_time"],
                                "dep_time": c["dep_time"],
                            }
                            for i, c in enumerate(onward_calls[:onward_calls_kept])
                        ]
                        if event_type == "departure"
                        else []
                    ),
                }
            )
        return events

    # ----------------------------------------------------------------------------------
    # Place search
    # ----------------------------------------------------------------------------------
    def search_places(self, name, number_of_results=25):
        """Name search returning stop places / stop points (LocationInformationRequest)."""
        inner = f"""<OJPLocationInformationRequest>
        <siri:RequestTimestamp>{{now}}</siri:RequestTimestamp>
        <InitialInput><Name>{escape(name)}</Name></InitialInput>
        <Restrictions>
          <Type>stop</Type>
          <NumberOfResults>{number_of_results}</NumberOfResults>
        </Restrictions>
      </OJPLocationInformationRequest>"""
        content = self._post(self._envelope(inner))
        try:
            root = ET.fromstring(content)
        except ET.ParseError as e:
            raise OJPRequestError(f"Could not parse XML: {e}")

        results = []
        for place in root.iterfind(".//ojp:PlaceResult/ojp:Place", NS):
            name_text = (
                _text(place, "ojp:Name/ojp:Text")
                or _text(place, ".//ojp:StopPlaceName/ojp:Text")
                or _text(place, ".//ojp:StopPointName/ojp:Text")
            )
            results.append(
                {
                    "name": name_text,
                    "stop_place_ref": _text(place, ".//ojp:StopPlaceRef"),
                    "stop_point_ref": _text(place, ".//siri:StopPointRef"),
                }
            )
        return results
