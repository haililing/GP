import argparse

from platform_app.factory import create_app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--inventory", action="store_true")
    parser.add_argument("--verify-ui", action="store_true")
    parser.add_argument("--verify-ui-mvp2", action="store_true")
    parser.add_argument("--verify-ui-p1", action="store_true")
    args = parser.parse_args()
    if args.verify_ui_p1:
        from .ui_check_p1 import ui_check_p1

        ui_check_p1()
        return
    if args.verify_ui_mvp2:
        from .ui_check_mvp2 import ui_check_mvp2

        ui_check_mvp2()
        return
    if args.verify_ui:
        from .ui_check import ui_check

        ui_check()
        return
    if args.inventory:
        from .inventory import inventory

        inventory()
        return
    from .runtime import Worker

    Worker(create_app()).run(once=args.once)


if __name__ == "__main__":
    main()
