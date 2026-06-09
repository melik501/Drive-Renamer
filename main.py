import warnings
warnings.filterwarnings("ignore", category=FutureWarning)

import os
import io
import time
import json
import re
from google import genai
from google.genai import types
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from google.genai.errors import APIError

SCOPES = ['https://www.googleapis.com/auth/drive']
FOLDER_ID = 'YOUR_FOLDER_ID'
GEMINI_API_KEY = 'YOUR_GEMINI_API_KEY'

client = genai.Client(api_key=GEMINI_API_KEY)
folder_cache = {}

def authenticate_drive():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return build('drive', 'v3', credentials=creds)

def get_or_create_folder(service, folder_name, parent_id):
    if folder_name in folder_cache:
        return folder_cache[folder_name]

    query = f"name='{folder_name}' and mimeType='application/vnd.google-apps.folder' and '{parent_id}' in parents and trashed=false"
    items = service.files().list(q=query, fields="files(id, name)").execute().get('files', [])

    if items:
        folder_id = items[0]['id']
    else:
        folder = service.files().create(
            body={'name': folder_name, 'mimeType': 'application/vnd.google-apps.folder', 'parents': [parent_id]},
            fields='id'
        ).execute()
        folder_id = folder.get('id')
        print(f"Created new folder: {folder_name}")

    folder_cache[folder_name] = folder_id
    return folder_id

def process_file_with_retry(client, service, file_id, old_name, mime_type, file_ext, previous_parents):
    max_retries, default_retry_delay = 3, 30
    
    for attempt in range(max_retries):
        try:
            request = service.files().get_media(fileId=file_id)
            fh = io.BytesIO()
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()

            fh.seek(0)
            document_part = types.Part.from_bytes(data=fh.read(), mime_type=mime_type)
            
            prompt = """
            Analyze this document to understand its context and purpose.
            Tasks:
            1. Category: Generate a short, highly descriptive category name (which will be used as a folder name) based on the document's primary subject. Use Title_Case with underscores, maximum 2 words (e.g., "Invoices", "University_Notes", "Manuals", "Personal_IDs", "Contracts").
            2. Name: Generate a descriptive filename. To ensure logical sorting in a folder, start the name with a smart prefix (e.g., YYYYMMDD for dated documents, Ch01/Lec04 for course materials, or sequential numbers). Follow this prefix with the specific subject. Do not include the file extension. Use underscores.
            Example names: "202605_Electricity_Bill", "Ch03_Thermodynamics_Summary", "01_Passport_Front".
            
            Output ONLY in JSON format. Example:
            {"category": "Utility_Bills", "name": "202605_Electricity_Bill"}
            """

            response = client.models.generate_content(
                model='gemini-3.1-flash-lite',
                contents=[prompt, document_part],
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            
            result = json.loads(response.text)
            category = result.get("category", "Other")
            new_name = result.get("name", "Unknown_Document")
            
            full_new_name = f"{new_name}{file_ext}"
            target_folder_id = get_or_create_folder(service, category, FOLDER_ID)

            service.files().update(
                fileId=file_id,
                addParents=target_folder_id,
                removeParents=previous_parents,
                body={'name': full_new_name}
            ).execute()
            
            print(f"Moved & Updated -> [{category}] / {full_new_name}")
            return True

        except APIError as e:
            error_msg = str(e).lower()
            if 'has no pages' in error_msg or 'unable to process input image' in error_msg:
                print(f"Corrupted file detected: {old_name}")
                return False
            
            if e.code in [429, 503]:
                match = re.search(r"Please retry in ([0-9.]+)s", str(e))
                wait_time = int(float(match.group(1))) + 2 if match else default_retry_delay
                print(f"[{attempt+1}/{max_retries}] API Limit: Waiting {wait_time} seconds...")
                time.sleep(wait_time)
                if not match: default_retry_delay *= 2
            else:
                print(f"Unexpected API Error ({old_name}): {e.message}")
                return False
        except Exception as e:
            print(f"System Error ({old_name}): {e}")
            return False
            
    print(f"Max retries reached, skipping: {old_name}")
    return False

def main():
    service = authenticate_drive()
    items, page_token = [], None
    
    print("Scanning files...")
    while True:
        results = service.files().list(
            q=f"'{FOLDER_ID}' in parents and trashed=false and mimeType != 'application/vnd.google-apps.folder'",
            fields="nextPageToken, files(id, name, mimeType, parents)",
            pageToken=page_token
        ).execute()
        
        items.extend(results.get('files', []))
        page_token = results.get('nextPageToken')
        if not page_token: break

    if not items:
        print('No documents found to process.')
        return

    print(f"Found {len(items)} documents. Starting process...")

    for item in items:
        file_id, old_name, mime_type = item['id'], item['name'], item['mimeType']
        previous_parents = ",".join(item.get('parents', []))
        file_ext = os.path.splitext(old_name)[1]

        if not (mime_type.startswith('image/') or mime_type == 'application/pdf'):
            print(f"Unsupported format skipped: {old_name}")
            continue

        print(f"\nProcessing: {old_name}")
        success = process_file_with_retry(client, service, file_id, old_name, mime_type, file_ext, previous_parents)
        
        if not success:
            try:
                corrupted_folder_id = get_or_create_folder(service, "Corrupted", FOLDER_ID)
                service.files().update(
                    fileId=file_id,
                    addParents=corrupted_folder_id,
                    removeParents=previous_parents
                ).execute()
                print(f"-> Moved to 'Corrupted' folder without renaming: {old_name}")
            except Exception as move_error:
                print(f"-> Error moving to 'Corrupted' folder: {move_error}")

if __name__ == '__main__':
    main()