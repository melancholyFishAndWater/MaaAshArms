import shutil
import sys
from pathlib import Path

assets_dir = Path(__file__).parent.parent.resolve() / "assets"


def configure_ocr_model():
    """把子模块里的默认 OCR 模型铺到 `assets/resource/model/ocr`。

    子模块在就每次都从源刷新——本地重复打包时目标目录是上一次的产物（未被 git 跟踪），
    以前 `ocr_dir.exists()` 为真就直接跳过，子模块更新后旧模型会一直被当成默认模型。
    子模块不在但已有旧目标时保留旧目录并明确警告；两者都没有才退出。
    """
    ocr_dir = assets_dir / "resource" / "model" / "ocr"
    assets_ocr_dir = assets_dir / "MaaCommonAssets" / "OCR"
    source = assets_ocr_dir / "ppocr_v6" / "small"
    if not source.is_dir():
        if ocr_dir.exists():
            print(
                f"Warning: default OCR model source missing ({source}); "
                "keeping existing OCR directory."
            )
            return
        print(f"File Not Found: {source}")
        print("本地请先执行：git submodule update --init --recursive")
        sys.exit(1)

    # 先删旧目标：`copytree(dirs_exist_ok=True)` 不会清理源里已经删掉的文件。
    if ocr_dir.exists():
        shutil.rmtree(ocr_dir)
    shutil.copytree(source, ocr_dir)


if __name__ == "__main__":
    configure_ocr_model()

    print("OCR model configured.")
