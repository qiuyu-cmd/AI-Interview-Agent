"""OpenSandbox README Quick Start, with explicit verification and logs."""
import asyncio
from datetime import datetime
from opensandbox import Sandbox
from opensandbox.models import WriteEntry


async def main():
    print(datetime.now().astimezone().isoformat(timespec="seconds"), "Quick Start")
    box = await Sandbox.create("alpine") #创建沙箱
    try:
        print("Sandbox ID:", box.id) #查看沙箱编号

        # 先在沙箱里运行 echo，确认本机能收到命令的输出。
        hello = await box.commands.run("echo 'Hello OpenSandbox!'")
        print(hello.logs.stdout[0].text.strip())

        # 脚本运行时，Shell 会把 $1 替换成传入的 OpenSandbox，并计算 2 + 2。
        script = 'echo "Hello $1"\necho "2 + 2 =" $((2 + 2))'
        #在沙箱内部创建脚本文件
        await box.files.write_files([WriteEntry(path="/tmp/hello.sh", data=script, mode=755)])
        result = await box.files.read_file("/tmp/hello.sh")#读取文件确认写入成功
        print("Read back /tmp/hello.sh:\n" + result)

        run = await box.commands.run("sh /tmp/hello.sh OpenSandbox")#沙箱能够执行命令，也能够运行我们写入的脚本。
        out = "".join(row.text for row in run.logs.stdout).strip()
        print(out, "exit_code =", run.exit_code, sep="\n")

        # 核对命令输出、读回的脚本和执行状态，任一项不符合预期就报错。
        if (hello.logs.stdout[0].text.strip() != "Hello OpenSandbox!" or
                result != script or out.split() != "Hello OpenSandbox 2 + 2 = 4".split()
                or run.error or hello.error or run.exit_code != 0):
            raise RuntimeError("Quick Start output mismatch")
    finally:
        await box.destroy()#销毁沙箱
        print("Destroyed:", box.id)

    print("PASS Quick Start")


if __name__ == "__main__":
    asyncio.run(main())
