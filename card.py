import asyncio,io
from pathlib import Path
import discord
from PIL import Image,ImageDraw,ImageFont,ImageOps
ROOT=Path(__file__).parent
def render(data,name,count):
    img=Image.open(ROOT/'ticket.jpg').convert('RGB')
    avatar=ImageOps.fit(Image.open(io.BytesIO(data)).convert('RGB'),(96,96))
    mask=Image.new('L',(96,96))
    ImageDraw.Draw(mask).ellipse((0,0,95,95),fill=255)
    img.paste(avatar,(6,36),mask)
    d=ImageDraw.Draw(img)
    for label,x,width in [(name,146,86),(str(count),239,66)]:
        for size in range(14,8,-1):
            font=ImageFont.truetype(str(ROOT/'DejaVuSans-Bold.ttf'),size)
            if d.textlength(label,font=font)<=width: break
        if d.textlength(label,font=font)>width:
            while d.textlength(label+'…',font=font)>width: label=label[:-1]
            label+='…'
        d.text((x,127),label,font=font,fill='#171517',anchor='mm')
    out=io.BytesIO()
    img.save(out,'PNG');out.seek(0)
    return out

async def welcome_payload(m,c):
    text=c.get('welcome_text') or 'Vannallo machane! Your all-access pass is ready. 🎟️'
    text=text.replace('{server}',m.guild.name).replace('{count}',str(m.guild.member_count or 0)).replace('{user}',m.mention).replace('{name}',discord.utils.escape_markdown(m.display_name))
    e=discord.Embed(title='Welcome to KEBOOZ!',description=text,color=0xEF321E)
    view=discord.ui.View(timeout=None)
    if m.guild.id==1534630330982727810:
        for label,cid in [('Rules',1561093526224109740),('Pick roles',1550225785430737047),('General chat',1534630334040113385)]:
            view.add_item(discord.ui.Button(label=label,url=f'https://discord.com/channels/{m.guild.id}/{cid}'))
    p=dict(content=m.mention,embed=e,allowed_mentions=discord.AllowedMentions(users=[m],roles=False,everyone=False))
    if view.children:p['view']=view
    data=await m.display_avatar.with_format('png').with_size(128).read()
    out=await asyncio.to_thread(render,data,m.name,m.guild.member_count or 0)
    p['file']=discord.File(out,filename='pass.png')
    e.set_image(url='attachment://pass.png')
    return p
