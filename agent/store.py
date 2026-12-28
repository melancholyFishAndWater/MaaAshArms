"""
持久化小变量的模块

含每日一次模块
"""

from abc import ABC, abstractmethod
from copy import deepcopy
import json
import os
import tempfile
from pathlib import Path
from datetime import timedelta, datetime
from typing import (
    Callable,
    Generic,
    Mapping,
    Optional,
    Sequence,
    TypeAlias,
    TypeVar,
    Union,
)

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition
from maa.custom_action import CustomAction
from maa.context import Context

from agentlog import log
from params import parse_params
from rect import DEFAULT_HIT_BOX

import factory
import battle_training


# JSON 标量：null / bool / number / string
JsonScalar: TypeAlias = Union[None, bool, int, float, str]

# JSON 值：标量 | 数组 | 对象（递归）
JsonValue: TypeAlias = Union[
    JsonScalar,
    Sequence["JsonValue"],
    Mapping[str, "JsonValue"],
]

JSON_VAR = TypeVar("JSON_VAR", bound=JsonValue)


class Store(Generic[JSON_VAR]):
    def __init__(
        self,
        state: str,
        get_default_func: Callable[[], JSON_VAR],
    ) -> None:
        """
        持久化管理一个数据

        使用set函数以触发持久化, 高频和大量写入数据时慎用

        Args:
            state (str): 存储文件名.
            get_default_func (Callable[[], JSON_VAR | dict[str, JSON_VAR]]): 无参获得默认值的函数.
        """
        # 原始 default 对象
        self.__get_default_func = get_default_func
        # 存储文件名
        self.__state = state
        # 持久化的数据
        self.__value = self.__load_data()

    @property
    def data_dir(self) -> Path:
        """状态文件目录：日志目录（debug）下的 store 文件夹。"""
        return Path(__file__).resolve().parents[1] / "debug" / "store"

    @property
    def value(self) -> JSON_VAR:
        return self.__value

    def __get_deepcopy_default(self) -> JSON_VAR:
        """
        使用深拷贝复制默认数据

        Returns:
            JsonScalar: 新的默认值对象
        """
        return deepcopy(self.__get_default_func())

    def __load_data(self) -> JSON_VAR:
        """
        加载数据
        """
        path = self.data_dir / self.__state
        try:
            data_ = (
                json.loads(path.read_text(encoding="utf-8"))
                if path.exists()
                else self.__get_deepcopy_default()
            )
            if not type(data_) == type(self.__get_default_func()):
                raise ValueError(f"类型错误, type={type(data_)}")
            return data_
        except Exception as e:
            log.warn(f"读取数据失败: path={path} err={e!r}")
            return self.__get_deepcopy_default()

    def __cleanup_tmp(self, tmp_path: str):
        """尽力删除临时文件，失败只警告，不影响调用方抛出的原始异常。"""
        try:
            os.unlink(tmp_path)
        except OSError as e:
            log.warn(f"清理临时文件失败: tmp={tmp_path}, err={e!r}")
        else:
            log.debug(f"已清理临时文件: tmp={tmp_path}")

    def __save(self):
        """
        持久化数据（原子写）

        先写临时文件，再原子替换；
        失败时会清理临时文件。

        Raises:
            Exception:
                - 创建临时文件失败
                - 写入临时文件失败
                - 原子替换失败
        """
        path = self.data_dir / self.__state
        path.parent.mkdir(parents=True, exist_ok=True)

        payload = json.dumps(self.__value, allow_nan=False)
        size = len(payload.encode("utf-8"))

        log.debug(f"开始保存数据: target={path}, state={self.__state}")

        # 1) 创建临时文件。此阶段失败说明文件可能根本没建出来
        try:
            f = tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=str(path.parent),
                prefix=path.name + ".",
                suffix=".tmp",
                delete=False,
            )
        except Exception as e:
            log.warn(
                f"创建临时文件失败: dir={path.parent}, prefix={path.name}, err={e!r}"
            )
            raise

        tmp_path = f.name

        # 2) 写入临时文件
        try:
            with f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
        except Exception as e:
            log.warn(f"写入临时文件失败: tmp={tmp_path}, err={e!r}")
            self.__cleanup_tmp(tmp_path)
            raise

        log.debug(f"临时文件写入完成: tmp={tmp_path}, bytes={size}")

        # 3) 原子替换。失败时临时文件仍完整存在
        try:
            os.replace(tmp_path, path)
        except Exception as e:
            log.warn(f"原子替换失败: tmp={tmp_path}, target={path}, err={e!r}")
            self.__cleanup_tmp(tmp_path)
            raise

        log.debug(f"保存成功: target={path}, bytes={size}")

    def is_default(self) -> bool:
        """
        判断当前数据是否为默认值

        Returns:
            bool: 是否为默认值
        """
        return self.__value == self.__get_default_func()

    def reset(self):
        """
        重置数据为默认值并触发写入
        """
        self.set(self.__get_deepcopy_default())

    def set(self, value: JSON_VAR):
        """
        设置数据并触发写入

        如果写入失败会弹出日志并复原内存中数据

        Args:
            value (JSON_VAR): Json可接受类型
        """
        temp = self.__value
        try:
            self.__value = value
            self.__save()
        except Exception as e:
            self.__value = temp
            log.warn(f"持久化数据失败 err={e!r}")


class Date(ABC, Generic[JSON_VAR]):
    def __init__(
        self,
        state: str,
        default: JSON_VAR,
        task_name: str,
    ):
        """
        日期管理类

        对外主要功能分为两部分:

        ### reco:
            返回 box == 今日执行过，否则禁用此节点
            可通过 custom_recognition_param.enable = false 强制不返回（取消每日一次）

        ### act:
            将数据存入 __data 并持久化

        Args:
            state (str): 存储文件名.
            default (JSON_VAR): 默认值, 必须是 json 可接受的值.
            task_name (str): 任务名称.
        """
        # 持久化的数据 dict[过时标志, 数据]
        self._default = default
        self._data = Store[dict[str, JSON_VAR]](
            state, lambda: {self._get_same_flag(): default}
        )
        self._task_name = task_name

    def get_value(self) -> JSON_VAR:
        flag = self._get_same_flag()
        if flag in self._data.value:
            return self._data.value[flag]
        return deepcopy(self._default)

    def get_now(self) -> datetime:
        """
        获取当前时间，凌晨 5 点跨天
        """
        # 凌晨 5 点跨天
        return datetime.now() - timedelta(hours=5)

    @abstractmethod
    def _get_same_flag(self) -> str:
        """
        相同标志
        """
        raise NotImplementedError("子类必须实现 _same_flag 属性")

    def is_enable(
        self,
        argv: CustomRecognition.AnalyzeArg,
    ) -> bool:
        """
        返回调用节点的 custom_recognition_param.enable 的值

        Args:
            argv (CustomRecognition.AnalyzeArg): 参数

        Returns:
            bool: 值
        """
        # 提取变量
        p = (
            parse_params(argv.custom_recognition_param)
            if argv.custom_recognition_param
            else {}
        )
        return bool(p.get("enable", True))

    def reco(
        self,
        context: Context,
        argv: CustomRecognition.AnalyzeArg,
        func: Callable[[JSON_VAR], bool] = bool,
    ) -> Optional[list[int]]:
        """
        若满足条件，则返回 box

        设置 custom_recognition_param.enable = false 以强制不返回

        Args:
            context (Context): 上下文
            argv (CustomRecognition.AnalyzeArg): reco 的 argv
            func (Callable[[JSON_VAR], bool], optional): 传入值, 判断是否满足条件. Defaults to bool.

        Returns:
            Optional[list[int]]: 跳过标志
        """

        # 判断是否启用检测 和 值是否满足条件
        if self.is_enable(argv) and func(self.get_value()):
            log.info(f"任务 {self._task_name} 今日已执行过")
            return DEFAULT_HIT_BOX
        else:
            b = context.override_pipeline({argv.node_name: {"enabled": False}})
            if b is None or not b:
                log.debug(f"禁用节点 {argv.node_name} 失败")
            return None

    def act(self, argv: CustomAction.RunArg, value: JSON_VAR) -> bool:
        """
        更新并写入数据

        Args:
            argv (CustomAction.RunArg): act的argv
            value (JSON_VAR): 数据

        Returns:
            bool: 始终返回 True, 会捕获并打印错误日志
        """
        try:
            self._data.set({self._get_same_flag(): value})
            log.debug(f"{argv.node_name} 更新数据为 {value}")
        except Exception as e:
            log.error(f"更新数据失败: {e}")
        return True


class Daily(Date, Generic[JSON_VAR]):
    def __init__(
        self,
        state: str,
        default: JSON_VAR,
        task_name: str,
    ):
        """
        每日一次管理类

        ## 具体功能实现见父类
        """
        super().__init__(state, default, task_name)

    def _get_same_flag(self) -> str:
        return self.get_now().strftime("%Y-%m-%d")


class Weekly(Date, Generic[JSON_VAR]):
    def __init__(
        self,
        state: str,
        default: JSON_VAR,
        task_name: str,
    ):
        """
        每周一次管理类

        ## 具体功能实现见父类
        """
        super().__init__(state, default, task_name)

    def _get_same_flag(self) -> str:
        now = self.get_now()
        today = now.date()
        monday = today - timedelta(days=today.weekday())
        monday.isoformat()
        return monday.strftime("%Y-%m-%d")


class Monthly(Date, Generic[JSON_VAR]):
    def __init__(
        self,
        state: str,
        default: JSON_VAR,
        task_name: str,
    ):
        """
        每月一次管理类

        ## 具体功能实现见父类
        """
        super().__init__(state, default, task_name)

    def _get_same_flag(self) -> str:
        return self.get_now().strftime("%Y-%m")


# ----- 每日赠礼 -----

_gift = Daily[bool]("daily_gift.json", False, "每日赠礼")


@AgentServer.custom_recognition("GiftStopDailyReco")
class GiftStopDailyReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        return _gift.reco(context, argv)


@AgentServer.custom_action("GiftDailyUpdateAct")
class GiftDailyUpdateAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        return _gift.act(argv, True)


# ----- 订单工厂 -----

_factory = Daily[int]("daily_factory.json", default=0, task_name="订单工厂")


@AgentServer.custom_recognition("FactoryStopDailyReco")
class FactoryStopDailyReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        r = _factory.reco(context, argv, func=lambda x: x >= 3)

        # 若启用每日一次，则将今日建造次数写入
        if _factory.is_enable(argv):
            factory.values.built_times = _factory.get_value()
        else:
            factory.values.built_times = 0
        return r


@AgentServer.custom_action("FactoryDailyUpdateAct")
class FactoryDailyUpdateAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        return _factory.act(argv, factory.values.built_times)


# ----- 训练所 -----


def _training_func(x: list[str]) -> bool:
    return len(x) > 0 and all(
        i in x for i in battle_training.values.battle_targets.keys()
    )


def _training_targets_from_init(context: Context) -> dict[str, str]:
    """读取 TrainingInit 当前 attach，避免用上一轮 battle_targets 判每日门控。"""
    data = context.get_node_data("TrainingInit") or {}
    attach = data.get("attach", {})
    return {k: v for k, v in attach.items() if v != "不进行"}


_training = Daily[list[str]]("daily_training.json", default=[], task_name="训练所")


@AgentServer.custom_recognition("TrainingStopDailyReco")
class TrainingStopDailyReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        targets = _training_targets_from_init(context)
        if not targets:
            # 未配置目标时不按空集合做全称判断，避免误停
            return None
        battle_training.values.battle_targets.clear()
        battle_training.values.battle_targets.update(targets)
        return _training.reco(context, argv, func=_training_func)


@AgentServer.custom_action("TrainingDailyUpdateAct")
class TrainingDailyUpdateAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        try:
            # 提取参数
            p = parse_params(argv.custom_action_param, "name")
            name = p.get("name")
            if type(name) != list:
                log.error(f"{argv.node_name} 错误的关卡名参数: {name}{(type(name))}")
                return False

            return _training.act(argv, sorted(set(_training.get_value()) | {*name}))
        except Exception as e:
            log.error(f"{argv.node_name} 参数解析失败: {e}")
            return False


# ----- 委派 -----

_entrust = Daily[bool]("daily_entrust.json", False, "每日委派")


@AgentServer.custom_recognition("EntrustStopDailyReco")
class EntrustStopDailyReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        return _entrust.reco(context, argv)


@AgentServer.custom_action("EntrustDailyUpdateAct")
class EntrustDailyUpdateAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        return _entrust.act(argv, True)


# ----- 作战企划室 -----

_shop = Daily[bool]("daily_shop.json", False, "作战企划室")


@AgentServer.custom_recognition("ShopProbeDailyReco")
class ShopProbeDailyReco(CustomRecognition):
    def analyze(
        self, context: Context, argv: CustomRecognition.AnalyzeArg
    ) -> list[int] | None:
        return _shop.reco(context, argv)


@AgentServer.custom_action("ShopDailyUpdateAct")
class ShopDailyUpdateAct(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult | bool:
        return _shop.act(argv, True)
