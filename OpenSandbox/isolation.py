"""Run both SDK commands and file isolation checks in fresh Alpine sandboxes."""
import asyncio
from datetime import datetime, timedelta
from opensandbox import Sandbox
from opensandbox.models import WriteEntry

PATH = "/tmp/osb-isolation.txt"#定义相同文件路径


# 统一记录检查结果，遇到失败就中断实验并指出失败项。
def check(ok, label):
    if not ok:
        raise RuntimeError("FAIL " + label)
    print("PASS", label)


# 在指定沙箱中运行命令，成功时返回输出，失败时报告沙箱名称和错误信息。
async def command(box, name, cmd):
    run = await box.commands.run(cmd)
    out = "".join(line.text for line in run.logs.stdout).strip()
    print(f"{name} $ {cmd}\n{out}  [exit={run.exit_code}]")
    if run.error or run.exit_code != 0:
        raise RuntimeError(f"{name}: {run.error} {run.logs.stderr}")
    return out


# 在指定沙箱的固定路径写入内容，文件已存在时覆盖原内容。
async def write(box, content):
    await box.files.write_files([WriteEntry(path=PATH, data=content)])


# 传入 None 时确认文件不存在，传入文本时用 cat 和 SDK 分别核对文件内容。
async def verify(box, name, expected):
    if expected is None:
        actual = await command(box, name, f"test ! -e {PATH} && echo ABSENT")
        expected = "ABSENT"
    else:
        actual = await command(box, name, f"cat {PATH}")
        if await box.files.read_file(PATH) != expected:
            raise RuntimeError("SDK file read mismatch")
    check(actual == expected, f"{name} {PATH} = {expected}")


async def main():
    print(datetime.now().astimezone().isoformat(timespec="seconds"), "SDK + isolation")
    live = {}
    try:
        # 用相同镜像创建 A 和 B，记录系统版本并确认两个实例的 ID 不同。
        for name in ("A", "B"):
            box = await Sandbox.create("alpine", timeout=timedelta(minutes=5))
            live[name] = box
            print(name, "Sandbox ID:", box.id)
            await command(box, name, "uname -s && cat /etc/alpine-release")
        a, b = live.values()
        check(a.id != b.id, "different sandbox IDs")

        # 先确认两边都没有测试文件，排除已有文件的干扰。
        print("1. Initial state")
        await verify(a, "A", None)
        await verify(b, "B", None)

        print("2. Only A writes")
        await write(a, "AAA")#在A中写入内容
        await verify(a, "A", "AAA")
        await verify(b, "B", None)#检查B中是否存在文件

        # B 在同一路径写入 BBB 后，A 应该仍能读到自己的 AAA。
        print("3. B writes at the identical path")
        await write(b, "BBB")
        await verify(a, "A", "AAA")
        await verify(b, "B", "BBB")

        # 把 A 的内容改为 CCC，检查 B 是否仍保留 BBB。
        print("4. A overwrites its copy")
        await write(a, "CCC")
        await verify(a, "A", "CCC")
        await verify(b, "B", "BBB")

        # 只删除 A 的文件，确认 B 的同名文件仍可读取。
        print("5. A removes its own test file")
        await command(a, "A", f"rm {PATH}")
        await verify(a, "A", None)
        await verify(b, "B", "BBB")

        # 销毁整个 A，再确认 B 仍能独立读取原来的内容。
        print("6. Destroy A, read B again")
        await a.destroy()
        del live["A"]
        print("Destroyed A:", a.id)
        await verify(b, "B", "BBB")
    finally:
        # 即使实验中途失败，也尝试回收 live 中的所有剩余实例，再检查清理结果。
        results = await asyncio.gather(*(item.destroy() for item in live.values()),
                                       return_exceptions=True)
        for (name, item), result in zip(live.items(), results):
            if isinstance(result, BaseException):
                raise result
            print(f"Destroyed {name}:", item.id)

    print("PASS SDK commands and all 6 isolation checks")


if __name__ == "__main__":
    asyncio.run(main())
