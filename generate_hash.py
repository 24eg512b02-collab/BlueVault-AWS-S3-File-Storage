"""Create a password hash for the ADMIN_PASSWORD_HASH setting.

Run:  python generate_hash.py
Then paste the printed line into your .env file.
"""
from getpass import getpass

from werkzeug.security import generate_password_hash


def main():
    password = getpass("Choose a password (min 8 characters): ")
    confirm = getpass("Type it again: ")

    if len(password) < 8:
        raise SystemExit("Password must be at least 8 characters.")
    if password != confirm:
        raise SystemExit("Passwords do not match.")

    hashed = generate_password_hash(password, method="pbkdf2:sha256", salt_length=16)
    print("\nCopy this line into your .env file:\n")
    print(f"ADMIN_PASSWORD_HASH='{hashed}'")


if __name__ == "__main__":
    main()
