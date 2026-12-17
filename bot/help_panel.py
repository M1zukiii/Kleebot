"""A compact category picker. Plain custom help files keep the text fallback."""

import discord


def categories(text):
    if not text.startswith("## "):
        return []
    result = []
    for block in text[3:].split("\n## "):
        parts = block.strip().split("\n", 2)
        if len(parts) != 3:
            return []
        title, intro, details = parts
        if not (
            0 < len(title) <= 80
            and 0 < len(intro) <= 90
            and 0 < len(details) + details.count("\n") <= 3800
        ):
            return []
        result.append((title, intro, details))
    return result if len(result) <= 24 and sum(len(a + b) + 12 for a, b, _ in result) <= 3800 else []


class HelpMenu(discord.ui.View):
    def __init__(self, sections):
        super().__init__(timeout=840)
        self.sections = sections
        self.topic.options = [discord.SelectOption(label="返回目录", value="home")] + [
            discord.SelectOption(label=name, description=summary, value=str(i))
            for i, (name, summary, _) in enumerate(sections)
        ]

    def card(self, selection="home"):
        if selection == "home":
            title = "Kleebot  ·  指令目录"
            body = "\n\n".join(f"**{name}**　{intro}" for name, intro, _ in self.sections)
        else:
            title, _, details = self.sections[int(selection)]
            body = details.replace("\n", "\n\n")
        card = discord.Embed(title=title, description=body, colour=0x5FB59F)
        card.set_footer(text="选分类查看用法  ·  /帮助 重新打开  ·  管理指令按权限执行")
        return card

    @discord.ui.select(placeholder="浏览指令分类")
    async def topic(self, interaction, select):
        card = self.card(select.values[0])
        if interaction.message.flags.ephemeral:
            await interaction.response.edit_message(embed=card, view=self)
        else:
            await interaction.response.send_message(
                embed=card, view=HelpMenu(self.sections), ephemeral=True
            )
