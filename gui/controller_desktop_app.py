"""Compatibility wrapper forwarding to laptop2_controller_app.controller_app."""

from laptop2_controller_app.controller_app import ErrorControllerWindow, main

__all__ = ["ErrorControllerWindow", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
