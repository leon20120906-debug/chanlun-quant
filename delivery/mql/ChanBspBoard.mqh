//+------------------------------------------------------------------+
//| ChanBspBoard.mqh - interactive 18-symbol BSP dashboard           |
//+------------------------------------------------------------------+
#ifndef CHAN_BSP_BOARD_MQH
#define CHAN_BSP_BOARD_MQH

bool g_bsp_board_collapsed=false;
int g_bsp_board_page=0;
bool g_bsp_board_layout_initialized=false;
bool g_bsp_board_last_narrow=false;
string g_bsp_board_active[],g_bsp_board_desired[];
string g_bsp_board_click_names[],g_bsp_board_click_symbols[];

const color BSP_BOARD_BG=C'13,20,29', BSP_BOARD_HEADER=C'22,32,45';
const color BSP_BOARD_ROW_A=C'20,29,40', BSP_BOARD_ROW_B=C'24,35,48';
const color BSP_BOARD_SELECTED=C'37,62,80', BSP_BOARD_BORDER=C'62,83,99';
const color BSP_BOARD_TEXT=C'224,232,238', BSP_BOARD_MUTED=C'144,160,171';
const color BSP_BOARD_ONLINE=C'72,203,144', BSP_BOARD_OFFLINE=C'238,175,72';

int g_marketFresh=0, g_structureFresh=0;

string BspBoardHealthLabel(const bool monitorAlive,const string connectionStatus,const int total,bool compact=false)
{
   if(!monitorAlive) return "○ 监控停止";
   if(connectionStatus=="connected")
   {
      if(g_marketFresh<=0) return compact?"○ 无新行情":"○ 已连接 · 无新行情";
      if(compact) return StringFormat("行情 %d/%d",g_marketFresh,total);
      return StringFormat("行情 %d/%d  结构 %d/%d",g_marketFresh,total,g_structureFresh,total);
   }
   if(connectionStatus=="reconnecting" || connectionStatus=="starting") return "◐ 正在重连";
   if(connectionStatus=="disconnected") return "○ 行情断开";
   if(connectionStatus=="stopped") return "○ 行情停止";
   return "○ 连接未知";
}

color BspBoardHealthColor(const bool monitorAlive,const string connectionStatus,const int total)
{
   return monitorAlive && connectionStatus=="connected" && total>0 &&
      g_marketFresh==total && g_structureFresh==total ? BSP_BOARD_ONLINE : BSP_BOARD_OFFLINE;
}

string BspBoardName(const string suffix){ return g_prefix+"board_"+suffix; }

string BspBoardRowKey(const string symbol)
{
   int first=0,second=0;
   for(int i=0;i<StringLen(symbol);i++)
   {
      int ch=StringGetCharacter(symbol,i);
      first=(first*131+ch)&0x7fffffff;
      second=(second*257+ch+i*17)&0x7fffffff;
   }
   return IntegerToString(first)+"_"+IntegerToString(second);
}

void BspBoardRememberObject(const string name)
{
   int size=ArraySize(g_bsp_board_desired);
   ArrayResize(g_bsp_board_desired,size+1);
   g_bsp_board_desired[size]=name;
}

bool BspBoardContains(const string &items[],const string name)
{
   for(int i=0;i<ArraySize(items);i++) if(items[i]==name) return true;
   return false;
}

void BspBoardRegisterClick(const string name,const string symbol="")
{
   int size=ArraySize(g_bsp_board_click_names);
   ArrayResize(g_bsp_board_click_names,size+1);
   ArrayResize(g_bsp_board_click_symbols,size+1);
   g_bsp_board_click_names[size]=name;
   g_bsp_board_click_symbols[size]=symbol;
}

void BspBoardObjectBase(const string name,const int x,const int y)
{
   ObjectSetInteger(0,name,OBJPROP_CORNER,CORNER_LEFT_UPPER);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,x);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetInteger(0,name,OBJPROP_HIDDEN,true);
   ObjectSetInteger(0,name,OBJPROP_SELECTED,false);
   ObjectSetInteger(0,name,OBJPROP_TIMEFRAMES,OBJ_ALL_PERIODS);
}

void BspBoardRectangle(const string name,const int x,const int y,const int width,
                       const int height,const color fill,const color border,
                       const bool clickable=false)
{
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_RECTANGLE_LABEL,0,0,0);
   BspBoardObjectBase(name,x,y);
   ObjectSetInteger(0,name,OBJPROP_XSIZE,MathMax(1,width));
   ObjectSetInteger(0,name,OBJPROP_YSIZE,MathMax(1,height));
   ObjectSetInteger(0,name,OBJPROP_BGCOLOR,fill);
   ObjectSetInteger(0,name,OBJPROP_BORDER_COLOR,border);
   ObjectSetInteger(0,name,OBJPROP_BORDER_TYPE,BORDER_FLAT);
   ObjectSetInteger(0,name,OBJPROP_BACK,false);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,clickable);
   ObjectSetInteger(0,name,OBJPROP_ZORDER,clickable?20:1);
   BspBoardRememberObject(name);
}

void BspBoardLabel(const string name,const int x,const int y,const string text,
                   const color ink,const int fontSize,const string font,
                   const bool clickable=false)
{
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_LABEL,0,0,0);
   BspBoardObjectBase(name,x,y);
   ObjectSetInteger(0,name,OBJPROP_ANCHOR,ANCHOR_LEFT_UPPER);
   ObjectSetInteger(0,name,OBJPROP_COLOR,ink);
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,BspPanelFont(fontSize));
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,clickable);
   ObjectSetInteger(0,name,OBJPROP_ZORDER,clickable?30:2);
   ObjectSetString(0,name,OBJPROP_FONT,font);
   ObjectSetString(0,name,OBJPROP_TEXT,text);
   ObjectSetString(0,name,OBJPROP_TOOLTIP,"\n");
   BspBoardRememberObject(name);
}

void BspBoardButton(const string name,const int x,const int y,const int width,
                    const int height,const string text,const color fill,
                    const color ink,const string tooltip)
{
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_BUTTON,0,0,0);
   BspBoardObjectBase(name,x,y);
   ObjectSetInteger(0,name,OBJPROP_XSIZE,MathMax(1,width));
   ObjectSetInteger(0,name,OBJPROP_YSIZE,MathMax(1,height));
   ObjectSetInteger(0,name,OBJPROP_BGCOLOR,fill);
   ObjectSetInteger(0,name,OBJPROP_BORDER_COLOR,BSP_BOARD_BORDER);
   ObjectSetInteger(0,name,OBJPROP_COLOR,ink);
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,BspPanelFont(10));
   ObjectSetInteger(0,name,OBJPROP_STATE,false);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,true);
   ObjectSetInteger(0,name,OBJPROP_ZORDER,40);
   ObjectSetString(0,name,OBJPROP_FONT,"KaiTi");
   ObjectSetString(0,name,OBJPROP_TEXT,text);
   ObjectSetString(0,name,OBJPROP_TOOLTIP,tooltip);
   BspBoardRememberObject(name);
   BspBoardRegisterClick(name);
}

string BspBoardShortSymbol(const string symbol,const int maxChars)
{
   if(StringLen(symbol)<=maxChars) return symbol;
   return StringSubstr(symbol,0,MathMax(1,maxChars-1))+"…";
}

void BspBoardBeginDraw()
{
   ArrayResize(g_bsp_board_desired,0);
   ArrayResize(g_bsp_board_click_names,0);
   ArrayResize(g_bsp_board_click_symbols,0);
}

void BspBoardFinishDraw()
{
   for(int i=0;i<ArraySize(g_bsp_board_active);i++)
      if(!BspBoardContains(g_bsp_board_desired,g_bsp_board_active[i]))
         ObjectDelete(0,g_bsp_board_active[i]);
   ArrayResize(g_bsp_board_active,ArraySize(g_bsp_board_desired));
   for(int i=0;i<ArraySize(g_bsp_board_desired);i++)
      g_bsp_board_active[i]=g_bsp_board_desired[i];
}

bool BspBoardNarrowLayout()
{
   int chartWidth=(int)ChartGetInteger(0,CHART_WIDTH_IN_PIXELS,0);
   bool narrow=chartWidth<690;
   if(!g_bsp_board_layout_initialized || (narrow && !g_bsp_board_last_narrow))
   {
      if(narrow) g_bsp_board_collapsed=true;
      g_bsp_board_layout_initialized=true;
   }
   g_bsp_board_last_narrow=narrow;
   return narrow;
}

bool BspBoardWantsSingleHudHidden()
{
   bool narrow=BspBoardNarrowLayout();
   return ShowDashboard && !g_bsp_board_collapsed && narrow;
}

void DrawBspBoard(const BspBoardRow &rows[],const bool monitorAlive,
                  const string connectionStatus)
{
   BspBoardBeginDraw();
   if(!ShowDashboard)
   {
      BspBoardFinishDraw();
      return;
   }

   int chartWidth=(int)ChartGetInteger(0,CHART_WIDTH_IN_PIXELS,0);
   int chartHeight=(int)ChartGetInteger(0,CHART_HEIGHT_IN_PIXELS,0);
   bool narrow=BspBoardNarrowLayout();

   int boardWidth=narrow?MathMax(160,MathMin(348,chartWidth-16))
                        :MathMin(356,MathMax(330,chartWidth-302));
   int x=narrow?MathMax(8,chartWidth-boardWidth-8)
               :MathMax(8,chartWidth-boardWidth-10);
   int y=8,headerHeight=33,rowHeight=24,footerHeight=29;
   string background=BspBoardName("background");
   string collapse=BspBoardName("collapse");

   if(g_bsp_board_collapsed)
   {
      int compactWidth=MathMin(boardWidth,238);
      x=MathMax(8,chartWidth-compactWidth-10);
      BspBoardRectangle(background,x,y,compactWidth,headerHeight,
                        BSP_BOARD_HEADER,BSP_BOARD_BORDER);
      // Keep the header behind the title and button across both layouts.
      BspBoardRectangle(BspBoardName("header"),x,y,compactWidth,headerHeight,
                        BSP_BOARD_HEADER,BSP_BOARD_HEADER);
      string health=BspBoardHealthLabel(monitorAlive,connectionStatus,ArraySize(rows),true);
      BspBoardLabel(BspBoardName("title"),x+11,y+8,
                    (compactWidth<210?"":"18品种买卖点  ")+health,
                    BspBoardHealthColor(monitorAlive,connectionStatus,ArraySize(rows)),10,"KaiTi");
      BspBoardButton(collapse,x+compactWidth-33,y+6,25,24,"+",
                     BSP_BOARD_BG,BSP_BOARD_TEXT,"展开18品种买卖点面板");
      BspBoardFinishDraw();
      return;
   }

   int available=MathMax(rowHeight,chartHeight-y-headerHeight-footerHeight-12);
   int perPage=MathMax(1,MathMin(ArraySize(rows),available/rowHeight));
   int pageCount=MathMax(1,(ArraySize(rows)+perPage-1)/perPage);
   if(g_bsp_board_page>=pageCount) g_bsp_board_page=pageCount-1;
   if(g_bsp_board_page<0) g_bsp_board_page=0;
   int firstRow=g_bsp_board_page*perPage;
   int visibleRows=MathMax(0,MathMin(perPage,ArraySize(rows)-firstRow));
   int bodyHeight=visibleRows*rowHeight;
   int totalHeight=headerHeight+bodyHeight+footerHeight;

   BspBoardRectangle(background,x,y,boardWidth,totalHeight,BSP_BOARD_BG,BSP_BOARD_BORDER);
   BspBoardRectangle(BspBoardName("header"),x,y,boardWidth,headerHeight,
                     BSP_BOARD_HEADER,BSP_BOARD_HEADER);
   BspBoardLabel(BspBoardName("title"),x+11,y+8,boardWidth<270?"":"18品种买卖点",
                 BSP_BOARD_TEXT,11,"KaiTi");
   BspBoardLabel(BspBoardName("online"),x+(boardWidth<270?11:119),y+9,
                 BspBoardHealthLabel(monitorAlive,connectionStatus,ArraySize(rows),boardWidth<320),
                 BspBoardHealthColor(monitorAlive,connectionStatus,ArraySize(rows)),9,"KaiTi");
   BspBoardButton(collapse,x+boardWidth-33,y+6,25,24,"−",
                  BSP_BOARD_BG,BSP_BOARD_TEXT,"折叠18品种买卖点面板");

   int clockWidth=53;
   int symbolWidth=narrow?MathMax(96,boardWidth*36/100)
                         :MathMax(132,boardWidth*37/100);
   int signalX=x+symbolWidth;
   int clockX=x+boardWidth-clockWidth;
   for(int offset=0;offset<visibleRows;offset++)
   {
      int index=firstRow+offset;
      BspBoardRow row=rows[index];
      string root=BspBoardName("row_"+BspBoardRowKey(row.symbol));
      int rowY=y+headerHeight+offset*rowHeight;
      color fill=(offset%2==0)?BSP_BOARD_ROW_A:BSP_BOARD_ROW_B;
      if(row.symbol==_Symbol) fill=BSP_BOARD_SELECTED;
      string hit=root+"_hit";
      BspBoardRectangle(hit,x+1,rowY,boardWidth-2,rowHeight,fill,fill,true);
      ObjectSetString(0,hit,OBJPROP_TOOLTIP,row.detail==""?row.symbol:row.detail);
      BspBoardRegisterClick(hit,row.symbol);

      string symbolLabel=root+"_symbol",signalLabel=root+"_signal",clockLabel=root+"_clock";
      BspBoardLabel(symbolLabel,x+9,rowY+6,
                    BspBoardShortSymbol(row.symbol,narrow?14:18),BSP_BOARD_TEXT,9,"KaiTi",true);
      BspBoardLabel(signalLabel,signalX,rowY+6,row.signal,row.ink,9,"KaiTi",true);
      BspBoardLabel(clockLabel,clockX,rowY+6,row.clock,BSP_BOARD_MUTED,9,"Times New Roman",true);
      ObjectSetString(0,symbolLabel,OBJPROP_TOOLTIP,row.detail);
      ObjectSetString(0,signalLabel,OBJPROP_TOOLTIP,row.detail);
      ObjectSetString(0,clockLabel,OBJPROP_TOOLTIP,row.detail);
      BspBoardRegisterClick(symbolLabel,row.symbol);
      BspBoardRegisterClick(signalLabel,row.symbol);
      BspBoardRegisterClick(clockLabel,row.symbol);
   }

   int footerY=y+headerHeight+bodyHeight;
   BspBoardRectangle(BspBoardName("footer"),x,footerY,boardWidth,footerHeight,
                     BSP_BOARD_HEADER,BSP_BOARD_HEADER);
   string pageText=IntegerToString(g_bsp_board_page+1)+" / "+IntegerToString(pageCount)
                   +"    共 "+IntegerToString(ArraySize(rows))+" 个";
   BspBoardLabel(BspBoardName("page"),x+boardWidth/2-39,footerY+8,
                 pageText,BSP_BOARD_MUTED,9,"KaiTi");
   if(pageCount>1)
   {
      BspBoardButton(BspBoardName("previous"),x+8,footerY+4,54,23,"‹ 上页",
                     BSP_BOARD_BG,BSP_BOARD_TEXT,"显示上一页");
      BspBoardButton(BspBoardName("next"),x+boardWidth-62,footerY+4,54,23,"下页 ›",
                     BSP_BOARD_BG,BSP_BOARD_TEXT,"显示下一页");
   }
   BspBoardFinishDraw();
}

bool BspBoardClick(const string name)
{
   if(name==BspBoardName("collapse"))
   {
      g_bsp_board_collapsed=!g_bsp_board_collapsed;
      return true;
   }
   if(name==BspBoardName("previous"))
   {
      if(g_bsp_board_page>0) g_bsp_board_page--;
      return true;
   }
   if(name==BspBoardName("next"))
   {
      g_bsp_board_page++;
      return true;
   }
   for(int i=0;i<ArraySize(g_bsp_board_click_names);i++)
   {
      if(name!=g_bsp_board_click_names[i] || g_bsp_board_click_symbols[i]=="") continue;
      string symbol=g_bsp_board_click_symbols[i];
      ResetLastError();
      if(!SymbolSelect(symbol,true))
      {
         PrintFormat("[BSP_BOARD] 无法选择品种 %s，错误 %d",symbol,GetLastError());
         return true;
      }
      if(!ChartSetSymbolPeriod(0,symbol,PERIOD_M1))
         PrintFormat("[BSP_BOARD] 无法切换到 %s M1，错误 %d",symbol,GetLastError());
      return true;
   }
   return false;
}

#endif // CHAN_BSP_BOARD_MQH

