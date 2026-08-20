"""键盘（按钮）构造辅助。

官方 Keyboard 结构：{"id": 模板ID} 或 {"content": {"rows": [{"buttons": [...]}]}}，
与 SDK 1.2.1 的 TypedDict 标注（顶层 rows）不符，这里按官方文档实现。
"""

from typing import List, Optional

from botpy.types.inline import Button, Keyboard, KeyboardRow, Permission

# action.type: 0 跳转按钮（http/小程序），1 回调按钮，2 指令按钮（自动插入 @bot data）
ACTION_JUMP, ACTION_CALLBACK, ACTION_COMMAND = 0, 1, 2
# style: 0 灰线框，1 蓝线框，2 白字，3 蓝底白字
STYLE_GRAY, STYLE_BLUE, STYLE_WHITE, STYLE_BLUE_BG = 0, 1, 2, 3
# permission.type: 0 指定用户，1 管理员，2 所有人
PERM_USER, PERM_ADMIN, PERM_ALL = 0, 1, 2


def make_button(
    button_id: str,
    label: str,
    data: str = "",
    action_type: int = ACTION_CALLBACK,
    style: int = STYLE_BLUE_BG,
    permission_type: int = PERM_ALL,
    specify_user_ids: Optional[List[str]] = None,
) -> Button:
    """构造一个按钮。

    - action_type: 0 跳转（data 为链接），1 回调（data 回传后台），2 指令（data 为指令文本）
    - style: 0 灰线框 / 1 蓝线框 / 2 白字 / 3 蓝底白字
    - permission_type: 0 指定用户 / 1 管理员 / 2 所有人
    """
    permission = Permission(type=permission_type)
    if specify_user_ids:
        permission["specify_user_ids"] = specify_user_ids
    return Button(
        id=button_id,
        render_data={"label": label, "style": style},
        action={"type": action_type, "data": data, "permission": permission},
    )


def make_keyboard(rows: List[List[Button]]) -> Keyboard:
    """按行构造键盘，返回 {content: {rows: [...]}} 结构。"""
    return Keyboard(content={"rows": [KeyboardRow(buttons=row) for row in rows]})


def make_keyboard_with_id(template_id: str) -> Keyboard:
    """使用平台预设模板 ID。"""
    return Keyboard(id=template_id)
