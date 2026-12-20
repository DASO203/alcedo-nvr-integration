# Changelog

## [0.9.7] - 2026-12-20

### Added
- **pCloud status in the Alcedo web UI** (needs the app 0.9.24): the integration tells the app what it uploads to pCloud, to which folder, how many uploads it made, the last upload and the last error - after every upload and every 5 minutes.
- It also tells the app the folder settings of pCloud Sync (target folder, watch folders, exclude patterns - never its login), so the app can warn when pCloud Sync uploads Alcedo's recording folder as well.
- **Sensors linked in the Alcedo web UI** (camera settings, app 0.9.24): any binary sensor or event entity of any integration starts the camera's alarms. The integration hands the web UI the sensors to choose from (motion, occupancy, doorbells, detections) and the links in use.
- **A ring-mqtt stream added as a normal RTSP camera** gets Ring's motion and doorbell sensors (found by its stream address, like a Ring camera).

## [0.9.6] - 2026-12-11

### Added
- Uploads alarms to pCloud that the Alcedo app hands over at the end of their retention time ("Keep recordings") because they are not in pCloud yet - the app keeps them locally until the upload is reported (needs app 0.9.16).

## [0.9.5] - 2026-12-11

### Fixed
- Alarms kept in pCloud play in the Alcedo app also when **pCloud Sync uploads the export folder itself** (watch folder) and the integration's own pCloud upload is off: the integration now tells the app that it can fetch pCloud links whenever pCloud Sync is installed (needs app 0.9.15).

## [0.9.4] - 2026-12-10

### Added
- **Alarms kept only in pCloud** (with the Alcedo NVR app 0.9.13 and its option *Keep alarms only at the export target*): after all files of an alarm were uploaded to pCloud, the integration reports it to the app, which then deletes its local copy. The app knows whether the integration uploads to pCloud and waits for this report before deleting anything.
- The app plays such alarms from pCloud: it asks the integration for a temporary pCloud link (the link never reaches the browser), and for the list of uploaded files to bring back older alarms into its event list.

## [0.9.3] - 2026-12-08

### Changed
- **No credentials of other integrations are read any more** (HACS review): the camera search no longer reads the Reolink integration's config entry. Host and channel come from the camera entity's stream only, and the search keeps no login at all - the Alcedo app gets name, kind and address of the cameras it could take over, nothing else.
- **Logins are handed over only after you picked a camera** (setup, Configure, a discovered camera or *Add camera* in the Alcedo web UI): only then the camera's stream source is read again and passed to the app. If the stream carries no login, a new step asks for it. Needs the Alcedo NVR app 0.9.9 for *Add camera* in its web UI.
- The API key is a hidden password field in the manual setup and in the re-authentication dialog.

## [0.9.2] - 2026-12-06

### Added
- **Every camera taken over from Home Assistant** (INSTAR, ONVIF, generic RTSP, ...): the motion / occupancy / doorbell sensors of its Home Assistant device now start Alcedo events too - like Ring and Reolink. Together with the Alcedo NVR app 0.9.2 every camera type records without extra set-up.

## [0.9.1] - 2026-12-04

### Fixed
- **Camera pictures flickered on dashboards**: when one picture request failed (e.g. while the Alcedo app restarted its cameras), the camera returned nothing and the dashboard card switched to its placeholder until the next refresh. The camera now keeps returning the last picture.
- **Ring motion did not start events** when the Ring camera was listed in the Alcedo app options (or taken over before the device link existed): the camera had no link to its Home Assistant device, so no sensor was followed - silently. The device is now also found by the camera's stream address (ring-mqtt info sensor) and by the info sensor itself.
- **Ring motion from Home Assistant's own Ring integration**: when ring-mqtt only delivers the stream and the Ring integration delivers motion and doorbell, its *event* entities (`event.<name>_motion`, `event.<name>_ding`) now start Alcedo events. Its device is matched by the Ring device id or the device / camera name.

### Added
- **Reolink cameras and doorbells**: the motion, person, vehicle, animal and package sensors and the **doorbell button** (visitor) of the Reolink integration start Alcedo events at once - only for the objects the camera watches for; the doorbell button always. Works for cameras taken over and for cameras from the app options (matched by host).
- The log says which sensors start events for which camera (and warns when no motion sensor of a Ring camera is found); the diagnostics show them and the last trigger sent.

## [0.9.0] - 2026-12-04

### Added
- **Ring motion starts Alcedo events by itself**: for Ring cameras taken over from ring-mqtt, the motion sensor (and the doorbell *ding* sensor) of the same device now start an event in Alcedo - the app opens the stream, records the event and lets the AI review it. While motion lasts, the event is extended every 10 seconds. No automation with `alcedo_nvr.trigger` is needed any more.

### Changed
- New Ring cameras are added with detection *Camera* (Ring's own motion detection) instead of *Off*.

## [0.8.2] - 2026-12-03

### Changed
- pCloud upload: **no date folders any more**. pCloud Sync put every file into `YYYY/MM/DD` sub folders (its option *Date folders for action uploads*, on by default). Alcedo now tells pCloud Sync to skip them, so all videos and pictures of all cameras are in one folder (`alcedo/`). Needs pCloud Sync 0.7.0; with older versions the upload still works, with date folders. Files uploaded before stay where they are and remain in the archive.

## [0.8.1] - 2026-12-03

### Added
- **Reauthentication**: when the Alcedo app rejects the API key (e.g. after reinstalling the app), Home Assistant shows *Reconfigure* for the integration. The flow asks for the new API key - if the app runs in the same Home Assistant, the current key is already filled in - checks it against the app and reloads the integration. No need to delete and re-add the integration any more.

## [0.8.0] - 2026-12-02

### Changed
- pCloud upload: **one folder for all cameras** (no folder per camera). With Alcedo NVR app 0.8.0 the files are named by local date, time and camera, e.g. `2026-12-02_08-27-38_Einfahrt.mp4`.
- The pCloud archive also recognises these new file names (older uploads keep working).

## [0.7.3] - 2026-12-01

### Changed
- **Adding the integration needs no input any more**: it reads host, port and API key of the running Alcedo NVR app from the Supervisor and goes straight to the camera selection. If it is already set up, the connection data is refreshed (e.g. after the app was reinstalled). Only if no app is running: *Search again* or - for an app on another machine - manual entry, which now says step by step where host, port and API key are shown in the Alcedo app.

## [0.7.2] - 2026-12-01

### Changed
- The Home Assistant cameras are sent to the Alcedo app right after the connection is established (before: up to 30 s after start), so "Add camera" in the app lists them immediately.
- Texts without Home Assistant menu paths.

## [0.7.1] - 2026-12-01

### Changed
- The integration is **English only**: setup, *Configure*, discovered cameras, actions, entities and the dashboard card are shown in English also when Home Assistant is set to another language (dates in the card in en-GB format). The German translation was removed.

## [0.7.0] - 2026-12-01

### Added
- The cameras found in Home Assistant are also offered in the **Alcedo web UI** ("Add camera" guide and a hint on the live page). The integration sends them to the app (Alcedo NVR app 0.7.0) after start, when cameras are added, every 6 hours and whenever the guide is opened. This works even if *Automatic camera search* (the "Discovered" notifications) is switched off.

## [0.6.0] - 2026-12-01

### Changed
- Cameras with privacy masks (Alcedo NVR app 0.6.0) no longer expose the raw RTSP stream. Their live view in Home Assistant is the masked MJPEG view of the app.

## [0.5.0] - 2026-12-01

### Added
- **What an alarm keeps** (video / pictures / both) in every camera dialog: setup, *Discovered*, *Take over cameras* and the manual guide. Pictures = picture series without permanent recording. Requires Alcedo NVR app 0.5.0.
- pCloud upload follows the choice: clip, picture series or both (events of older app versions: clip + snapshot as before).
- Event attributes `images` and `capture`.

## [0.4.0] - 2026-12-01

### Added
- **Add a camera manually - guided**, during setup and under *Configure → Add a camera manually*. Only name, address (IP, host name or RTSP URL) and login are needed; the Alcedo app recognises the camera (Reolink incl. recorders with several channels, INSTAR, other RTSP cameras). No camera type to choose, no stream paths to look up. If no stream is found, the guide asks for the RTSP address and shows typical examples. Requires Alcedo NVR app 0.4.0.
- Setup: if Home Assistant has no camera yet, or after taking over cameras, the guide offers to add more cameras manually.

### Changed
- *Configure → Take over cameras from Home Assistant* offers to add a camera manually when there is nothing to take over (instead of closing).

## [0.3.0] - 2026-11-25

### Added
- **Take over cameras that already exist in Home Assistant** - Reolink integration (host, login, channel → camera AI is used), Generic camera / ONVIF / other RTSP cameras, INSTAR (`/11`), ring-mqtt (`stream_Source`). No second setup.
  - during setup (step "Take over existing cameras")
  - later as **discovered device** ("New camera: Einfahrt") with one confirmation; *Ignore* hides it for good
  - *Configure → Take over cameras from Home Assistant / Remove taken-over cameras*
- **pCloud archive**: uploads are remembered; alarms whose local files were already deleted stay in the timeline card (marked ☁) and are streamed back from pCloud. Older uploads are found by listing the pCloud folder. Requires pCloud Sync 0.2.0.
- Option *Automatic camera search* (on/off)

### Changed
- Setup and options rewritten: guided steps, a menu under *Configure*, every field explained (German and English)
- The integration reloads itself when the app's camera list changes; devices of removed cameras are cleaned up

## [0.2.0] - 2026-11-25

### Added
- Dashboard card `custom:alcedo-timeline-card` (registered automatically): timeline of all cameras for 24 h / 3 days / 7 days, click to play clips or recordings, one-click **timelapse**
- Action `alcedo_nvr.create_timelapse` (returns the file path, e.g. for pCloud Sync)
- Signed media proxy for clips, recordings, snapshots and timelapses (whitelisted paths only)

## [0.1.0] - 2026-11-25

### Added
- Discovery of the Alcedo NVR app via the Supervisor, manual setup as fallback
- Camera, alarm (AI confirmed), activity, recording and push connection entities
- Sensors with the AI description, event / alarm counters, storage, AI status, pCloud uploads
- Detection switch per camera
- Media browser for event clips and snapshots
- Event `alcedo_nvr_event` and action `alcedo_nvr.trigger` (e.g. Ring)
- Automatic upload of finished events via pCloud Sync
- English and German translations
