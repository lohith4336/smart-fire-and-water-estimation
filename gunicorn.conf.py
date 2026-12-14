"""Also cover Render services that start with just 'gunicorn app:app'."""
workers = 1
threads = 16
timeout = 120
control_socket_disable = True
