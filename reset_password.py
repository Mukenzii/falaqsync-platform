"""Set a new password for a local account. Run it in a terminal; the password is typed, never echoed or logged.

    python3 reset_password.py                 # the only administrator
    python3 reset_password.py user@example.com
If there are no accounts yet, it creates the first administrator instead.
"""
import getpass
import secrets
import sys
import auth
from import_catalog import save


def first_admin():
    """No accounts yet: create the administrator here, since the site has no registration."""
    username = input('Administrator logini yoki emaili: ').strip()
    name = input('Ism: ').strip()
    password = getpass.getpass('Parol (8–128 belgi): ')
    if getpass.getpass('Parolni takrorlang: ') != password:
        raise SystemExit('Parollar bir xil emas. Hech narsa o‘zgarmadi.')
    with auth.LOCK:
        s = auth.store()
        if s['users']:
            raise SystemExit('Hisoblar allaqachon bor.')
        try:
            auth.new_user(s, {'username': username, 'name': name, 'password': password}, 'admin')
        except ValueError as exc:
            raise SystemExit(str(exc) + ' Hech narsa o‘zgarmadi.')
        save('accounts.json', s)
    print('Administrator yaratildi. http://127.0.0.1:8765/login orqali kiring.')


def main():
    if not auth.store()['users']:
        return first_admin()
    with auth.LOCK:
        s = auth.store()
        if len(sys.argv) > 1:
            user = next((u for u in s['users'] if u['username'] == sys.argv[1].strip().lower()), None)
        else:
            admins = [u for u in s['users'] if u['role'] == 'admin']
            user = admins[0] if len(admins) == 1 else None
        if not user:
            raise SystemExit('Hisob topilmadi. Loginni ko‘rsating: python3 reset_password.py LOGIN')
    print('Hisob:', user['username'], f"({user['role']})")
    password = getpass.getpass('Yangi parol (8–128 belgi): ')
    if not 8 <= len(password) <= 128:
        raise SystemExit('Parol 8–128 belgi bo‘lishi kerak. Hech narsa o‘zgarmadi.')
    if getpass.getpass('Parolni takrorlang: ') != password:
        raise SystemExit('Parollar bir xil emas. Hech narsa o‘zgarmadi.')
    with auth.LOCK:
        s = auth.store()
        user = next(u for u in s['users'] if u['id'] == user['id'])
        user['salt'] = secrets.token_hex(16)
        user['passwordHash'] = auth.password_hash(password, user['salt'])
        user['active'] = True
        # Sign out every open session of this account.
        s['sessions'] = {k: v for k, v in s['sessions'].items() if v.get('userId') != user['id']}
        save('accounts.json', s)
    print('Parol yangilandi. http://127.0.0.1:8765/login orqali kiring.')


if __name__ == '__main__':
    from storage_lock import workspace_lock
    with workspace_lock():
        main()
