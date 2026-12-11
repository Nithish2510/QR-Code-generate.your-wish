Personal Details QR Code & Digital ID Card Generator

A lightweight, self-contained Python project that collects a user's name, age, photo, and personal details and generates a real, scannable QR code PNG alongside a formatted Digital ID Card PNG.

It includes a built-in pure-Python ISO/IEC 18004 QR code encoder and a local web server (http.server), so it runs out of the box on both Desktop (Windows, macOS, Linux) and Android (Pydroid 3) without needing qrcode or flask.

Key Features

Zero External QR or Web Frameworks: Uses a built-in pure-Python QR encoder (Byte mode, Versions 1–14, Reed-Solomon Error Correction Levels M and H) and Python's standard http.server.

Web Interface & CLI Modes: Use the browser form by default or switch to terminal prompts with --cli.

Photo Integration: Crops an uploaded photo into a circular badge with a white border and embeds it safely in the center of the QR code (plus displays it on the Digital ID Card and live profile page).

Three Scannable QR Modes:

Readable Text: Displays all entered personal details directly when scanned offline.

vCard 3.0 Contact: Lets smartphone cameras save the name, phone, email, address, age, blood group, and notes directly to contacts.

Live Profile Page Link: Opens a styled profile page containing the uploaded photo and personal details for devices on the same Wi-Fi network.

Pydroid 3 & Cross-Platform Output: Automatically selects a writable qr_output/ directory (current folder, Android Downloads, home directory, or system temp folder).

Requirements

Python 3.8 or higher (compatible with Python 3.13+)

Pillow (PIL) for rendering PNG images

Install Pillow if it is not already available:

pip install pillow


Project Structure

.
├── personal_qr_project.py   # Main application (QR encoder, ID card renderer, Web UI, CLI)
├── README.md                # Project documentation
└── qr_output/               # Auto-created folder storing generated *_qr.png and *_id_card.png files


How to Run

1. Web App Mode (Default)

Start the local web server:

python personal_qr_project.py


Open http://127.0.0.1:8000 in your browser (it opens automatically on desktop).

Enter Full Name, Age, optional contact/personal details, and upload a Photo.

Choose the desired QR Code Scan Behavior (Readable Personal Details, vCard Contact, or Live Profile Page Link).

Click Generate Real QR Code to preview and download the QR code PNG, Digital ID Card PNG, or open the live profile page.

Tip for Live Profile Page Link: To scan the profile link from another phone, connect both devices to the same Wi-Fi network and use the LAN URL printed in the terminal (for example, http://192.168.x.x:8000).

2. Terminal / CLI Mode

Run directly in a console or Pydroid 3 terminal:

python personal_qr_project.py --cli


Follow the prompts to enter personal details and an optional photo path. The script saves <name>_qr.png and <name>_id_card.png inside qr_output/.

Input Fields

Field

Required

Description

Full Name

Yes

Displayed on the ID card and encoded in the QR payload

Age

Yes

Numeric value between 1 and 130

Photo

No

Image file embedded in the QR center, ID card, and profile page

Phone Number

No

Contact number (clickable in vCard mode)

Email Address

No

Contact email address

Address / City

No

Location or mailing address

Blood Group

No

Optional medical info (e.g., O+)

Personal Details / Bio

No

Additional notes, role, or emergency details

Technical Overview

QR Encoding: Implements Galois Field GF(256) arithmetic, Reed-Solomon error correction codewords, finder/alignment/timing patterns, format and version info bits, zigzag placement, and 8-mask penalty optimization.

Error Correction Safety: Defaults to Level H (30% recovery) so the center circular photo (~20% of QR width) does not break scannability; automatically falls back to Level M with a smaller center badge (~14%) for longer payloads up to ~450 characters.

Form Handling: Parses multipart/form-data uploads via Python's standard email.parser.BytesParser, avoiding the deprecated cgi module.
