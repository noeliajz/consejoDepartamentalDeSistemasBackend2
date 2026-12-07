"""Script auxiliar para vincular Google Drive por OAuth 2.0 desde la terminal.

Uso:
    python conectar_drive.py

Abre el navegador con la cuenta configurada en GOOGLE_DRIVE_ACCOUNT_EMAIL
(por defecto consejodepsistemas@gmail.com) y guarda token.pickle para el backend.
"""

import os
from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

load_dotenv()

from app.services.drive_service import (
    SCOPES,
    _credentials_path,
    _default_account_email,
    _save_credentials,
    get_or_create_target_folder,
)


def main():
    creds_path = _credentials_path()
    if not os.path.exists(creds_path):
        raise SystemExit(f"No se encontró {creds_path}.")

    account_hint = _default_account_email()
    print(f"Iniciando autorización OAuth 2.0 para: {account_hint}")
    flow = InstalledAppFlow.from_client_secrets_file(creds_path, SCOPES)
    creds = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
        login_hint=account_hint,
    )
    _save_credentials(creds)

    service = build("drive", "v3", credentials=creds, cache_discovery=False)
    about = service.about().get(fields="user(emailAddress, displayName)").execute()
    email = about.get("user", {}).get("emailAddress")
    folder_id, folder_name = get_or_create_target_folder(service)

    print("Google Drive conectado correctamente.")
    print(f"Cuenta vinculada: {email}")
    if folder_id:
        print(f"Carpeta institucional: {folder_name} (https://drive.google.com/drive/folders/{folder_id})")


if __name__ == "__main__":
    main()
