//+------------------------------------------------------------------+
//| ChanBspFocus.mqh                                                 |
//| Compact current-symbol BSP panel and right-edge marker.          |
//+------------------------------------------------------------------+
#ifndef CHAN_BSP_FOCUS_MQH
#define CHAN_BSP_FOCUS_MQH

bool     g_bsp_focus_collapsed = false;
bool     g_bsp_focus_suppressed = false;
BspFocus g_bsp_focus_last;

string BspFocusName(const string suffix)
{
   return g_prefix + "focus_" + suffix;
}

void BspFocusDelete(const string suffix)
{
   string name = BspFocusName(suffix);
   if(ObjectFind(0, name) >= 0) ObjectDelete(0, name);
}

void BspFocusDeletePanel()
{
   string names[] = {"panel", "accent", "header", "toggle", "signal", "clock",
                     "l2", "l1", "progress", "detail"};
   for(int i = 0; i < ArraySize(names); i++) BspFocusDelete(names[i]);
}

void BspFocusDeleteMarker()
{
   BspFocusDelete("point_marker");
   BspFocusDelete("point_code");
   BspFocusDelete("point_label");
}

void BspFocusSetCommon(const string name, const color ink, const string tooltip,
                       const bool selectable = false)
{
   ObjectSetInteger(0, name, OBJPROP_COLOR, ink);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, selectable);
   ObjectSetInteger(0, name, OBJPROP_SELECTED, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, !selectable);
   ObjectSetInteger(0, name, OBJPROP_BACK, false);
   ObjectSetInteger(0, name, OBJPROP_TIMEFRAMES, OBJ_ALL_PERIODS);
   ObjectSetInteger(0, name, OBJPROP_ZORDER, selectable ? 95 : 90);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, tooltip);
}

void BspFocusRectangle(const string suffix, const int x, const int y,
                       const int width, const int height, const color fill,
                       const color border)
{
   string name = BspFocusName(suffix);
   if(ObjectFind(0, name) < 0 && !ObjectCreate(0, name, OBJ_RECTANGLE_LABEL, 0, 0, 0)) return;
   ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, y);
   ObjectSetInteger(0, name, OBJPROP_XSIZE, width);
   ObjectSetInteger(0, name, OBJPROP_YSIZE, height);
   ObjectSetInteger(0, name, OBJPROP_BGCOLOR, fill);
   ObjectSetInteger(0, name, OBJPROP_BORDER_TYPE, BORDER_FLAT);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 1);
   BspFocusSetCommon(name, border, "", false);
}

void BspFocusLabel(const string suffix, const int x, const int y, const string text,
                   const color ink, const int size, const string font,
                   const string tooltip = "", const bool selectable = false,
                   const ENUM_ANCHOR_POINT anchor = ANCHOR_LEFT_UPPER)
{
   string name = BspFocusName(suffix);
   if(ObjectFind(0, name) < 0 && !ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0)) return;
   ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_ANCHOR, anchor);
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, y);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, BspPanelFont(size));
   ObjectSetString(0, name, OBJPROP_FONT, font);
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   BspFocusSetCommon(name, ink, tooltip, selectable);
}

string BspFocusShort(const string text, const int limit)
{
   if(StringLen(text) <= limit) return text;
   return StringSubstr(text, 0, MathMax(1, limit - 1)) + "…";
}

color BspFocusStageColor(const BspFocus &f)
{
   if(f.ink != clrNONE) return f.ink;
   if(f.stage == "formal") return f.side == "sell" ? SellColor : BuyColor;
   if(f.stage == "warning") return WarningColor;
   if(f.stage == "near") return C'89,194,214';
   if(f.stage == "stale_formal" || f.stage == "stale_warning") return C'151,136,104';
   if(f.stage == "invalid" || f.stage == "error") return InvalidationColor;
   if(f.stage == "stale") return C'122,136,148';
   return C'177,190,201';
}

void BspFocusDrawPanel(const BspFocus &f)
{
   if(!ShowLivePanel)
   {
      BspFocusDeletePanel();
      return;
   }

   long chartWidth = ChartGetInteger(0, CHART_WIDTH_IN_PIXELS, 0);
   int panelWidth = chartWidth > 0 && chartWidth < 720 ? 232 : 278;
   int panelX = 10;
   int panelY = 48;
   int panelHeight = g_bsp_focus_collapsed ? 34 : 132;
   color accent = BspFocusStageColor(f);

   BspFocusRectangle("panel", panelX, panelY, panelWidth, panelHeight,
                     C'14,23,32', C'57,77,92');
   BspFocusRectangle("accent", panelX, panelY, 4, panelHeight, accent, accent);
   BspFocusLabel("header", panelX + 13, panelY + 7,
                 BspFocusShort(f.symbol, panelWidth < 250 ? 20 : 28) + "  ·  M1",
                 C'224,232,239', 10, "KaiTi", f.symbol);
   BspFocusLabel("toggle", panelX + panelWidth - 12, panelY + 7,
                 g_bsp_focus_collapsed ? "+" : "−", C'165,182,194', 12,
                 "Times New Roman", g_bsp_focus_collapsed ? "展开单品种状态" : "收起单品种状态",
                 true, ANCHOR_RIGHT_UPPER);

   if(g_bsp_focus_collapsed)
   {
      string names[] = {"signal", "clock", "l2", "l1", "progress", "detail"};
      for(int i = 0; i < ArraySize(names); i++) BspFocusDelete(names[i]);
      return;
   }

   BspFocusLabel("signal", panelX + 13, panelY + 30,
                 BspFocusShort(f.signal == "" ? "等待结构" : f.signal, panelWidth < 250 ? 10 : 13),
                 accent, panelWidth < 250 ? 11 : 12, "KaiTi", f.detail);
   string clockText = (f.clock == "" ? "--:--" : f.clock)
                    + (f.source == "" ? "" : "  ·  " + f.source);
   BspFocusLabel("clock", panelX + panelWidth - 12, panelY + 32, clockText,
                 C'151,168,180', 9, "KaiTi", f.detail, false, ANCHOR_RIGHT_UPPER);
   BspFocusLabel("l2", panelX + 13, panelY + 56,
                 "L2  " + BspFocusShort(f.l2 == "" ? "等待数据" : f.l2, panelWidth < 250 ? 14 : 17),
                 C'199,210,219', 9, "KaiTi", f.l2);
   BspFocusLabel("l1", panelX + 13, panelY + 76,
                 "L1  " + BspFocusShort(f.l1 == "" ? "等待数据" : f.l1, panelWidth < 250 ? 14 : 17),
                 C'199,210,219', 9, "KaiTi", f.l1);
   BspFocusLabel("progress", panelX + 13, panelY + 98,
                 "区间套  " + (f.progress == "" ? "—" : f.progress),
                 C'120,202,183', 9, "KaiTi", f.detail);
   BspFocusLabel("detail", panelX + 102, panelY + 98,
                 BspFocusShort(f.detail, panelWidth < 250 ? 9 : 12),
                 C'145,162,174', 9, "KaiTi", f.detail);
}

bool BspFocusMarkerVisible(const BspFocus &f)
{
   if(f.point_time <= 0 || f.point_price <= 0.0) return false;
   if(f.stage == "formal") return ShowCurrentTriggers;
   if(f.stage == "warning") return ShowWarnings;
   if(f.stage == "near") return ShowPredictions;
   return false;
}

void BspFocusDrawMarker(const BspFocus &f)
{
   if(!BspFocusMarkerVisible(f))
   {
      BspFocusDeleteMarker();
      return;
   }

   bool buy = f.side == "buy";
   color ink = BspFocusStageColor(f);
   string glyph = f.stage == "formal" ? "●" : (f.stage == "warning" ? (buy ? "△" : "▽") : "◇");
   string kind = f.stage == "formal" ? "正式" : (f.stage == "warning" ? "预警" : "接近");
   string sideText = buy ? "买点" : "卖点";
   string tooltip = kind + sideText + " " + f.code
                  + (f.point_time<f.signal_time ? "\n转折 " : "\n标记 ") + TimeToString(f.point_time, TIME_DATE | TIME_MINUTES)
                  + " @ " + DoubleToString(f.point_price, _Digits)
                  + (f.signal_time > 0 ? "\n提示 " + TimeToString(f.signal_time, TIME_DATE | TIME_MINUTES) : "")
                  + (f.detail == "" ? "" : "\n" + f.detail);

   string marker = BspFocusName("point_marker");
   if(ObjectFind(0, marker) < 0 && !ObjectCreate(0, marker, OBJ_TEXT, 0, f.point_time, f.point_price)) return;
   ObjectMove(0, marker, 0, f.point_time, f.point_price);
   ObjectSetString(0, marker, OBJPROP_TEXT, glyph);
   ObjectSetString(0, marker, OBJPROP_FONT, "Times New Roman");
   ObjectSetInteger(0, marker, OBJPROP_FONTSIZE, MathMax(9, MarkerFontSize));
   ObjectSetInteger(0, marker, OBJPROP_ANCHOR, ANCHOR_CENTER);
   BspFocusSetCommon(marker, ink, tooltip, false);

   double labelPrice = f.point_price + (buy ? -1.0 : 1.0) * MathMax(1, LabelOffsetPoints) * _Point;
   string codeName = BspFocusName("point_code");
   if(ObjectFind(0, codeName) < 0)
      ObjectCreate(0, codeName, OBJ_TEXT, 0, f.point_time, labelPrice);
   ObjectMove(0, codeName, 0, f.point_time, labelPrice);
   ObjectSetString(0, codeName, OBJPROP_TEXT, f.code + " ");
   ObjectSetString(0, codeName, OBJPROP_FONT, "Times New Roman");
   ObjectSetInteger(0, codeName, OBJPROP_FONTSIZE, MathMax(8, LabelFontSize));
   ObjectSetInteger(0, codeName, OBJPROP_ANCHOR, buy ? ANCHOR_RIGHT_UPPER : ANCHOR_RIGHT_LOWER);
   BspFocusSetCommon(codeName, ink, tooltip, false);

   string label = BspFocusName("point_label");
   if(ObjectFind(0, label) < 0)
      ObjectCreate(0, label, OBJ_TEXT, 0, f.point_time, labelPrice);
   ObjectMove(0, label, 0, f.point_time, labelPrice);
   ObjectSetString(0, label, OBJPROP_TEXT, " " + kind + sideText);
   ObjectSetString(0, label, OBJPROP_FONT, "KaiTi");
   ObjectSetInteger(0, label, OBJPROP_FONTSIZE, MathMax(8, LabelFontSize));
   ObjectSetInteger(0, label, OBJPROP_ANCHOR, buy ? ANCHOR_LEFT_UPPER : ANCHOR_LEFT_LOWER);
   BspFocusSetCommon(label, ink, tooltip, false);
}

void BspFocusDrawLimit(const BspFocus &f)
{
   string name = BspFocusName("limit");
   bool active = f.limit > 0.0 && (f.stage == "near" || f.stage == "warning" || f.stage == "formal");
   if(!active)
   {
      if(ObjectFind(0, name) >= 0) ObjectDelete(0, name);
      return;
   }
   if(ObjectFind(0, name) < 0 && !ObjectCreate(0, name, OBJ_HLINE, 0, 0, f.limit)) return;
   ObjectSetDouble(0, name, OBJPROP_PRICE, f.limit);
   ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DASH);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 1);
   BspFocusSetCommon(name, InvalidationColor,
                     "买卖点失效线 @ " + DoubleToString(f.limit, _Digits), false);
}

void DrawBspFocus(const BspFocus &f, const bool suppress = false)
{
   g_bsp_focus_last = f;
   g_bsp_focus_suppressed = suppress;
   if(suppress) BspFocusDeletePanel();
   else BspFocusDrawPanel(f);
   BspFocusDrawMarker(f);
   BspFocusDrawLimit(f);
}

bool BspFocusClick(const string name)
{
   if(name != BspFocusName("toggle")) return false;
   g_bsp_focus_collapsed = !g_bsp_focus_collapsed;
   DrawBspFocus(g_bsp_focus_last, g_bsp_focus_suppressed);
   ChartRedraw(0);
   return true;
}

#endif // CHAN_BSP_FOCUS_MQH
