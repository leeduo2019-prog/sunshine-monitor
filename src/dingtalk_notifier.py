#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
钉钉群机器人 Webhook 推送模块
支持加签验证、Markdown 格式、异常捕获、超时设置
"""

import json
import time
import hmac
import hashlib
import base64
import urllib.parse
import logging
import requests
import re
from typing import List, Optional

from config import DingTalkConfig

logger = logging.getLogger(__name__)


class DingTalkNotifier:
    """钉钉消息推送器"""

    def __init__(self):
        self.webhook = DingTalkConfig.WEBHOOK_URL
        self.secret = DingTalkConfig.SECRET
        self.timeout = DingTalkConfig.TIMEOUT

        if not self.webhook:
            logger.error("钉钉 Webhook URL 为空，请检查 .env 文件中的 DINGTALK_WEBHOOK_URL")
        if not self.secret:
            logger.error("钉钉 Secret 为空，请检查 .env 文件中的 DINGTALK_SECRET")

    def _generate_sign(self) -> tuple:
        """
        生成钉钉加签参数

        Returns:
            tuple: (timestamp, sign)
        """
        if not self.secret:
            return None, None

        timestamp = str(round(time.time() * 1000))
        string_to_sign = f'{timestamp}\n{self.secret}'
        hmac_code = hmac.new(
            self.secret.encode('utf-8'),
            string_to_sign.encode('utf-8'),
            digestmod=hashlib.sha256
        ).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))

        return timestamp, sign

    def _build_url(self) -> str:
        """构建带加签参数的 Webhook URL"""
        timestamp, sign = self._generate_sign()

        if timestamp and sign:
            return f'{self.webhook}&timestamp={timestamp}&sign={sign}'
        return self.webhook

    def send_markdown(
        self,
        title: str,
        text: str,
        at_mobiles: Optional[List[str]] = None,
        at_all: bool = False
    ) -> bool:
        """
        发送 Markdown 格式消息

        Args:
            title: 消息标题（首屏展示）
            text: Markdown 格式正文
            at_mobiles: @指定手机号列表
            at_all: 是否 @所有人

        Returns:
            bool: 发送是否成功
        """
        url = self._build_url()

        headers = {
            'Content-Type': 'application/json; charset=utf-8'
        }

        payload = {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": text
            },
            "at": {
                "atMobiles": at_mobiles or [],
                "atAll": at_all
            }
        }

        try:
            response = requests.post(
                url,
                headers=headers,
                data=json.dumps(payload),
                timeout=self.timeout
            )
            response.raise_for_status()

            result = response.json()

            if result.get('errcode') == 0:
                logger.info(f"钉钉消息发送成功: {title}")
                return True
            else:
                logger.error("DingTalk rejected message: %s", result.get("errcode"))
                return False

        except requests.exceptions.Timeout:
            logger.error(f"钉钉消息发送超时（{self.timeout}s）")
            return False
        except requests.exceptions.RequestException as e:
            logger.error("DingTalk error: %s", type(e).__name__)
            return False
        except Exception as e:
            logger.error("DingTalk error: %s", type(e).__name__)
            return False


def safeText(value):
    return re.sub(r"[\[\]()<>*#`@]", " ", " ".join(value.split()))[:160]


def render(item):
    lines = ["### " + safeText(item["name"])]
    fields = [
        ("招标人", "owner"), ("编号", "code"), ("发布时间", "date"),
        ("报名截止", "registration"), ("文件获取截止", "download"),
        ("投标截止", "deadline"), ("筛选依据", "reason"),
        ("AI 摘要", "summary"), ("金额原文", "budget"), ("资格原文", "qualification"),
    ]
    if item.get("supplement"):
        fields = fields[-3:]
    for label, field in fields:
        if item.get(field):
            lines.append(f"- {label}：{safeText(item[field])}")
    lines.append(f"[查看公告]({item['url']})")
    return "\n".join(lines)


def batches(items):
    batch = []
    size = 0
    for item in items:
        length = len(render(item).encode("utf-8")) + 2
        if batch and size + length > 12000:
            yield batch
            batch = []
            size = 0
        batch.append(item)
        size += length
    if batch:
        yield batch


ARCHIVE_DOWNLOAD_URL = "https://raw.githubusercontent.com/leeduo2019-prog/sunshine-monitor/gh-pages/data/historical-notices.xlsx"


def sendBatch(items):
    if not items:
        return True
    kind = "条公告补充分析" if items[0].get("supplement") else "条待关注公告"
    title = f"【阳光平台监控】{len(items)} {kind}"
    text = "## " + title + "\n\n" + "\n\n".join(map(render, items))
    footer = f"> 北京时间，AI 仅供参考，请核对公告原文。\n\n[下载最新版历史公告 Excel]({ARCHIVE_DOWNLOAD_URL})"
    return DingTalkNotifier().send_markdown(title, f"{text}\n\n{footer}")


def sendStatus(message):
    return DingTalkNotifier().send_markdown("【阳光平台监控】运行结果", "## 阳光平台监控\n\n" + message)
