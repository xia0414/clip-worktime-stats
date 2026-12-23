"""CLIP 工时统计 - 程序入口。不带参数启动图形界面；带参数运行命令行版本。"""
import sys


def entry() -> int:
    if len(sys.argv) > 1:
        from clip_worktime.cli import main as cli_main

        return cli_main(sys.argv[1:])
    from clip_worktime.gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(entry())
