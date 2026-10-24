//+------------------------------------------------------------------+
//| DrawChanLinesv1_v3.mq5                                               |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

input string DisplayJsonFileName = "{SYMBOL}_KL_TYPE_K_1M_mt5_display.json";

input string JsonFileName1 = "{SYMBOL}_KL_TYPE_K_1M_L0.json";
input string Prefix1       = "seg_l0_";
input color  DefaultColor1 = clrSilver;
input int    LineWidth1    = 1;
input ENUM_LINE_STYLE LineStyle1 = STYLE_SOLID;

input string JsonFileName2 = "{SYMBOL}_KL_TYPE_K_1M_L1.json";
input string Prefix2       = "seg_l1_";
input color  DefaultColor2 = clrYellow;
input int    LineWidth2    = 2;
input ENUM_LINE_STYLE LineStyle2 = STYLE_SOLID;

input string JsonFileName3 = "{SYMBOL}_KL_TYPE_K_1M_L2.json";
input string Prefix3       = "seg_l2_";
input color  DefaultColor3 = clrWhite;
input int    LineWidth3    = 3;
input ENUM_LINE_STYLE LineStyle3 = STYLE_SOLID;

input ENUM_LINE_STYLE IncompleteLineStyle = STYLE_DASH;
input int    IncompleteLineWidth = 1;

const bool   ShowBspSignals        = false; // hard-retired; old BSP readers cannot be enabled
input string BspFlowFileName       = "{SYMBOL}_KL_TYPE_K_1M_bsp_flow.json";
input string BspPrefix             = "bsp_";
input int    BspDisplayCaseCount   = 5;
input bool   ShowBspEnterSignals   = true;
input bool   ShowBspPrepareSignals = true;
input bool   ShowBspWaitSignals    = false;
input color  BspBuyColor           = clrRed;
input color  BspSellColor          = clrLime;
input color  BspPrepareColor       = clrDeepSkyBlue;
input int    BspArrowSize          = 2;
input int    BspTextFontSize       = 8;
input int    BspArrowOffsetPoints  = 80;
input int    BspTextOffsetPoints   = 140;

input bool   ShowL1Centers          = true;
input string L1CenterPrefix         = "l1_center_";
input color  L1CenterColor          = clrDodgerBlue;
input int    L1CenterBorderWidth    = 1;
input ENUM_LINE_STYLE L1CenterStyle = STYLE_DOT;
input bool   ShowL1CenterLabels     = true;
input int    L1CenterLabelFontSize  = 8;

input bool   ShowL2Centers          = true;
input string L2CenterPrefix         = "l2_center_";
input color  L2CenterColor          = clrOrange;
input int    L2CenterBorderWidth    = 2;
input ENUM_LINE_STYLE L2CenterStyle = STYLE_DASH;
input bool   ShowL2CenterLabels     = true;
input int    L2CenterLabelFontSize  = 9;

const bool   ShowEaSignal           = false; // hard-retired; old EA readers cannot be enabled
input string EaPrefix               = "ea_signal_";
input color  EaBuyColor             = clrMagenta;
input color  EaSellColor            = clrGold;

input bool   UseFullHistoryL0L1 = false;
input int    RefreshSeconds = 1800;
// Fast period switching: when revision/fingerprint meta matches, trust existing
// chart objects instead of reading full MB-scale JSON and ObjectFind-ing every line.
input bool   TrustCachedObjectsOnSwitch = true;
input int    RevisionProbeBytes = 2048;
string g_lastRevision1 = "";
string g_lastRevision2 = "";
string g_lastRevision3 = "";
string g_lastBspSignature = "";
string BuildMetaObjectName(string actualPrefix, string slotName)
{
   return "__DrawChanLinesv1_META__" + slotName + "__" + actualPrefix;
}

string BuildRenderStateFingerprint(
   string fileName,
   string actualPrefix,
   color lineColor,
   int lineWidth,
   ENUM_LINE_STYLE lineStyle)
{
   return fileName + "|"
      + actualPrefix + "|"
      + IntegerToString((int)lineColor) + "|"
      + IntegerToString(lineWidth) + "|"
      + IntegerToString((int)lineStyle) + "|"
      + IntegerToString((int)IncompleteLineStyle) + "|"
      + IntegerToString(IncompleteLineWidth);
}

bool TryReadSlotMeta(string metaName, string &fingerprint, string &revision, int &objectCount)
{
   if(ObjectFind(0, metaName) < 0)
      return false;

   string text = ObjectGetString(0, metaName, OBJPROP_TEXT);
   if(StringLen(text) == 0)
      return false;

   string parts[];
   int count = StringSplit(text, '\n', parts);
   if(count < 3)
      return false;

   fingerprint = parts[0];
   revision = parts[1];
   objectCount = (int)StringToInteger(parts[2]);
   return true;
}

void WriteSlotMeta(string metaName, string fingerprint, string revision, int objectCount)
{
   if(ObjectFind(0, metaName) < 0)
   {
      if(!ObjectCreate(0, metaName, OBJ_LABEL, 0, 0, 0))
         return;
      ObjectSetInteger(0, metaName, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, metaName, OBJPROP_XDISTANCE, 0);
      ObjectSetInteger(0, metaName, OBJPROP_YDISTANCE, 0);
   }

   ObjectSetString(0, metaName, OBJPROP_TEXT, fingerprint + "\n" + revision + "\n" + IntegerToString(objectCount));
   ObjectSetInteger(0, metaName, OBJPROP_HIDDEN, true);
   ObjectSetInteger(0, metaName, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, metaName, OBJPROP_SELECTED, false);
   ObjectSetInteger(0, metaName, OBJPROP_COLOR, clrNONE);
}

bool SlotObjectsExist(string actualPrefix, int expectedCount)
{
   if(expectedCount <= 0)
      return true;

   for(int i = 0; i < expectedCount; i++)
   {
      string objName = actualPrefix + IntegerToString(i);
      if(ObjectFind(0, objName) < 0)
         return false;
   }

   return true;
}

// ---------- 工具函数 ----------
string Trim(string s)
{
   int start = 0;
   int end   = StringLen(s) - 1;
   while(start <= end && StringGetCharacter(s, start) <= 32) start++;
   while(end >= start && StringGetCharacter(s, end) <= 32) end--;
   if(start > end) return("");
   return StringSubstr(s, start, end - start + 1);
}

string NormalizeJsonText(string text)
{
   string clean = "";
   for(int i = 0; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(ch >= 32)
         clean += StringSubstr(text, i, 1);
   }
   return clean;
}

bool ReadJsonFileText(string fileName, string &json)
{
   json = "";

   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle != INVALID_HANDLE)
   {
      int fileSize = (int)FileSize(handle);
      if(fileSize > 0)
         json = FileReadString(handle, fileSize);
      FileClose(handle);

      if(StringFind(json, "\"segments\"") >= 0
         || StringFind(json, "\"final_segments\"") >= 0
         || StringFind(json, "\"final_l1_segments\"") >= 0
         || StringFind(json, "\"final_l2_segments\"") >= 0
         || StringFind(json, "\"recent_cases\"") >= 0
         || StringFind(json, "\"selected_case\"") >= 0)
         return true;
   }

   // Fallback for broker terminals/builds where binary string reads are
   // incomplete or where the JSON was written as text records. This is slower
   // than the binary fast path, but it preserves the original working behavior.
   handle = FileOpen(fileName, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return false;

   json = "";
   while(!FileIsEnding(handle))
      json += FileReadString(handle);

   FileClose(handle);
   return true;
}


bool ReadJsonFilePrefix(string fileName, int maxBytes, string &jsonPrefix)
{
   jsonPrefix = "";
   int bytesToRead = MathMax(256, maxBytes);

   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle != INVALID_HANDLE)
   {
      int fileSize = (int)FileSize(handle);
      if(fileSize > 0)
      {
         int count = MathMin(fileSize, bytesToRead);
         jsonPrefix = FileReadString(handle, count);
      }
      FileClose(handle);
      if(StringFind(jsonPrefix, "\"revision\"") >= 0)
         return true;
   }

   handle = FileOpen(fileName, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return false;

   jsonPrefix = "";
   while(!FileIsEnding(handle) && StringLen(jsonPrefix) < bytesToRead)
      jsonPrefix += FileReadString(handle);
   FileClose(handle);
   return StringLen(jsonPrefix) > 0;
}

string GetJsonValue(string obj, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(obj, keypat);
   if(kpos < 0) return("");
   int colon = StringFind(obj, ":", kpos + StringLen(keypat));
   if(colon < 0) return("");
   int i = colon + 1;
   while(i < StringLen(obj))
   {
      int ch = StringGetCharacter(obj, i);
      if(ch != 32 && ch != 9 && ch != 10 && ch != 13) break;
      i++;
   }
   if(i >= StringLen(obj)) return("");

   int ch = StringGetCharacter(obj, i);
   if(ch == 34)
   {
      int endq = StringFind(obj, "\"", i + 1);
      if(endq < 0) return("");
      return StringSubstr(obj, i + 1, endq - (i + 1));
   }

   int comma = StringFind(obj, ",", i);
   int endpos = (comma < 0) ? StringLen(obj) : comma;
   string val = StringSubstr(obj, i, endpos - i);
   return Trim(val);
}

bool JsonBoolValue(string obj, string key, bool defaultValue)
{
   string value = Trim(GetJsonValue(obj, key));
   if(value == "")
      return defaultValue;
   if(value == "true" || value == "1" || value == "True" || value == "TRUE")
      return true;
   if(value == "false" || value == "0" || value == "False" || value == "FALSE")
      return false;
   return defaultValue;
}

int FindMatchingJsonChar(string text, int openPos, int openChar, int closeChar)
{
   int depth = 0;
   bool inString = false;
   bool escaped = false;
   for(int i = openPos; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(inString)
      {
         if(escaped)
         {
            escaped = false;
            continue;
         }
         if(ch == 92)
         {
            escaped = true;
            continue;
         }
         if(ch == 34)
            inString = false;
         continue;
      }

      if(ch == 34)
      {
         inString = true;
         continue;
      }
      if(ch == openChar)
         depth++;
      if(ch == closeChar)
      {
         depth--;
         if(depth == 0)
            return i;
      }
   }
   return -1;
}

string ExtractJsonObjectByKey(string json, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(json, keypat);
   if(kpos < 0)
      return "";
   int openPos = StringFind(json, "{", kpos + StringLen(keypat));
   if(openPos < 0)
      return "";
   int closePos = FindMatchingJsonChar(json, openPos, 123, 125);
   if(closePos < 0)
      return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

string ExtractJsonArrayByKey(string json, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(json, keypat);
   if(kpos < 0)
      return "";
   int openPos = StringFind(json, "[", kpos + StringLen(keypat));
   if(openPos < 0)
      return "";
   int closePos = FindMatchingJsonChar(json, openPos, 91, 93);
   if(closePos < 0)
      return "";
   return StringSubstr(json, openPos + 1, closePos - openPos - 1);
}

int SimpleTextChecksum(string text)
{
   int checksum = 0;
   for(int i = 0; i < StringLen(text); i++)
      checksum = (checksum * 131 + StringGetCharacter(text, i)) & 0x7fffffff;
   return checksum;
}

string BuildSlotPrefix(string basePrefix, string slotName)
{
   string prefix = Trim(basePrefix);
   if(StringLen(prefix) == 0)
      return slotName + "_";
   return prefix + slotName + "_";
}

string SafeFileToken(string s)
{
   string text = Trim(s);
   string chars[] = {" ", "'", "/", "\\", ":", "."};
   for(int i = 0; i < ArraySize(chars); i++)
      StringReplace(text, chars[i], "_");
   return text;
}

string ResolveLevelToken()
{
   ENUM_TIMEFRAMES tf = (ENUM_TIMEFRAMES)Period();
   if(tf == PERIOD_M1)  return "KL_TYPE_K_1M";
   if(tf == PERIOD_M5)  return "KL_TYPE_K_5M";
   if(tf == PERIOD_M15) return "KL_TYPE_K_15M";
   if(tf == PERIOD_M30) return "KL_TYPE_K_30M";
   if(tf == PERIOD_H1)  return "KL_TYPE_K_60M";
   if(tf == PERIOD_H4)  return "KL_TYPE_K_4H";
   if(tf == PERIOD_D1)  return "KL_TYPE_K_DAY";
   return "KL_TYPE_K_1M";
}

string ResolveJsonFileName(string templateText)
{
   string resolved = Trim(templateText);
   string safeSymbol = SafeFileToken(_Symbol);
   string levelToken = ResolveLevelToken();
   StringReplace(resolved, "{SYMBOL}", safeSymbol);
   StringReplace(resolved, "{LEVEL}", levelToken);
   return resolved;
}

string ResolveFallbackJsonFileName(string fileName)
{
   string resolved = Trim(fileName);
   if(FileIsExist(resolved))
      return resolved;

   string alt = resolved;
   if(StringFind(alt, "_combined_full.json") >= 0)
   {
      StringReplace(alt, "_combined_full.json", "_L1_full.json");
      if(FileIsExist(alt))
         return alt;
   }

   alt = resolved;
   if(StringFind(alt, "_L1_full.json") >= 0)
   {
      StringReplace(alt, "_L1_full.json", "_combined_full.json");
      if(FileIsExist(alt))
         return alt;
   }

   if(StringFind(alt, "_combined.json") >= 0)
   {
      StringReplace(alt, "_combined.json", "_L1.json");
      if(FileIsExist(alt))
         return alt;
   }

   alt = resolved;
   if(StringFind(alt, "_L1.json") >= 0)
   {
      StringReplace(alt, "_L1.json", "_combined.json");
      if(FileIsExist(alt))
         return alt;
   }

   return resolved;
}

string ResolveSlotJsonFileName(const string slotName, const string templateText)
{
   string resolved = ResolveJsonFileName(templateText);
   if(!UseFullHistoryL0L1)
      return ResolveFallbackJsonFileName(resolved);

   string alt = resolved;
   if(slotName == "L0")
   {
      if(StringFind(alt, "_L0.json") >= 0)
      {
         StringReplace(alt, "_L0.json", "_L0_full.json");
         return ResolveFallbackJsonFileName(alt);
      }
      return ResolveFallbackJsonFileName(resolved);
   }

   if(slotName == "L1")
   {
      if(StringFind(alt, "_combined.json") >= 0)
      {
         StringReplace(alt, "_combined.json", "_combined_full.json");
         return ResolveFallbackJsonFileName(alt);
      }
      if(StringFind(alt, "_L1.json") >= 0)
      {
         StringReplace(alt, "_L1.json", "_L1_full.json");
         return ResolveFallbackJsonFileName(alt);
      }
      return ResolveFallbackJsonFileName(resolved);
   }

   return ResolveFallbackJsonFileName(resolved);
}

// 将各种格式的时间字符串转换为 datetime

string ResolveBspFlowJsonFileName()
{
   string resolved = ResolveJsonFileName(BspFlowFileName);
   if(FileIsExist(resolved))
      return resolved;

   string alt = resolved;
   string levelToken = ResolveLevelToken();
   if(levelToken != "KL_TYPE_K_1M" && StringFind(alt, levelToken) >= 0)
   {
      StringReplace(alt, levelToken, "KL_TYPE_K_1M");
      if(FileIsExist(alt))
         return alt;
   }

   alt = ResolveSlotJsonFileName("L0", JsonFileName1);
   if(StringFind(alt, "_L0_full.json") >= 0)
   {
      StringReplace(alt, "_L0_full.json", "_bsp_flow.json");
      if(FileIsExist(alt))
         return alt;
   }

   alt = ResolveSlotJsonFileName("L0", JsonFileName1);
   if(StringFind(alt, "_L0.json") >= 0)
   {
      StringReplace(alt, "_L0.json", "_bsp_flow.json");
      if(FileIsExist(alt))
         return alt;
   }

   return resolved;
}

datetime ParseDateTime(string timeStr)
{
   timeStr = Trim(timeStr);
   timeStr = NormalizeJsonText(timeStr);
   StringReplace(timeStr, "T", " ");
   StringReplace(timeStr, "Z", "");
   StringReplace(timeStr, ".", "-");
   StringReplace(timeStr, "/", "-");

   string datePart = "";
   string timePart = "00:00:00";
   int spacePos = StringFind(timeStr, " ");
   if(spacePos >= 0)
   {
      datePart = StringSubstr(timeStr, 0, spacePos);
      timePart = StringSubstr(timeStr, spacePos + 1);
   }
   else
   {
      datePart = timeStr;
   }

   string timeParts[];
   int timePartsCount = StringSplit(timePart, ':', timeParts);
   if(timePartsCount == 2)
      timePart += ":00";

   string dateParts[];
   int datePartsCount = StringSplit(datePart, '-', dateParts);
   if(datePartsCount == 3)
   {
      if(StringLen(dateParts[1]) == 1) dateParts[1] = "0" + dateParts[1];
      if(StringLen(dateParts[2]) == 1) dateParts[2] = "0" + dateParts[2];
      datePart = dateParts[0] + "." + dateParts[1] + "." + dateParts[2];
      string fullTimeStr = datePart + " " + timePart;
      return StringToTime(fullTimeStr);
   }

   return 0;
}

int FindSegmentArrayPosition(string json)
{
   int segPos = StringFind(json, "\"segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_l1_segments\"");
   if(segPos < 0) segPos = StringFind(json, "\"final_l2_segments\"");
   return segPos;
}

// 删除当前图表上以 prefix 开头的对象
void DeleteOldPrefixedObjects(string prefix)
{
   if(StringLen(prefix) == 0)
      return;

   int total = ObjectsTotal(0);
   for(int i = total - 1; i >= 0; i--)
   {
      string nm = ObjectName(0, i);
      if(StringLen(nm) >= StringLen(prefix) && StringFind(nm, prefix) == 0)
         ObjectDelete(0, nm);
   }
}

bool SamePrice(double left, double right)
{
   return MathAbs(left - right) < _Point * 0.5;
}

datetime GetObjectPointTime(string objName, int pointIndex)
{
   return (datetime)ObjectGetInteger(0, objName, OBJPROP_TIME, pointIndex);
}

double GetObjectPointPrice(string objName, int pointIndex)
{
   return ObjectGetDouble(0, objName, OBJPROP_PRICE, pointIndex);
}

void SetObjectPoint(string objName, int pointIndex, datetime pointTime, double pointPrice)
{
   ObjectSetInteger(0, objName, OBJPROP_TIME, pointIndex, pointTime);
   ObjectSetDouble(0, objName, OBJPROP_PRICE, pointIndex, pointPrice);
}

bool SetObjectPointIfDifferent(string objName, int pointIndex, datetime pointTime, double pointPrice)
{
   datetime currentTime = GetObjectPointTime(objName, pointIndex);
   double currentPrice = GetObjectPointPrice(objName, pointIndex);
   if(currentTime == pointTime && SamePrice(currentPrice, pointPrice))
      return false;

   SetObjectPoint(objName, pointIndex, pointTime, pointPrice);
   return true;
}

bool IsDecimalDigits(string text)
{
   if(StringLen(text) == 0)
      return false;

   for(int i = 0; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(ch < 48 || ch > 57)
         return false;
   }
   return true;
}

int IndexedObjectSuffix(string objName, string head)
{
   if(StringLen(objName) <= StringLen(head))
      return -1;
   if(StringFind(objName, head) != 0)
      return -1;

   string suffix = StringSubstr(objName, StringLen(head));
   if(!IsDecimalDigits(suffix))
      return -1;

   return (int)StringToInteger(suffix);
}

bool DrawSegmentsFromJsonSlot(
   const string slotName,
   const string jsonFileName,
   const string prefix,
   const color lineColor,
   const int lineWidth,
   const ENUM_LINE_STYLE lineStyle,
   string &lastRevision)
{
   string fileName = ResolveSlotJsonFileName(slotName, jsonFileName);
   if(StringLen(fileName) == 0)
      return false;

   string actualPrefix = BuildSlotPrefix(prefix, slotName);
   string metaName = BuildMetaObjectName(actualPrefix, slotName);
   string renderFingerprint = BuildRenderStateFingerprint(fileName, actualPrefix, lineColor, lineWidth, lineStyle);

   string cachedFingerprint = "";
   string cachedRevision = "";
   int cachedObjectCount = 0;
   bool hasMeta = TryReadSlotMeta(metaName, cachedFingerprint, cachedRevision, cachedObjectCount);
   if(hasMeta && cachedFingerprint == renderFingerprint)
   {
      string revisionProbe = "";
      if(ReadJsonFilePrefix(fileName, RevisionProbeBytes, revisionProbe))
      {
         string probeRevision = GetJsonValue(revisionProbe, "revision");
         if(probeRevision != "" && probeRevision == cachedRevision)
         {
            if(TrustCachedObjectsOnSwitch || SlotObjectsExist(actualPrefix, cachedObjectCount))
            {
               lastRevision = probeRevision;
               return false;
            }
         }
      }
   }

   string json = "";
   if(!ReadJsonFileText(fileName, json))
   {
      PrintFormat("[%s] 无法打开 JSON 文件: %s (请放在 MQL5/Files/)", slotName, fileName);
      return false;
   }

   json = Trim(json);
   if(StringLen(json) == 0)
   {
      PrintFormat("[%s] JSON 文件为空: %s", slotName, fileName);
      return false;
   }

   string revision = GetJsonValue(json, "revision");
   if(revision != "")
   {
      if(hasMeta && cachedFingerprint == renderFingerprint && cachedRevision == revision)
      {
         if(TrustCachedObjectsOnSwitch || SlotObjectsExist(actualPrefix, cachedObjectCount))
         {
            lastRevision = revision;
            return false;
         }
      }
   }

   int segPos = FindSegmentArrayPosition(json);
   if(segPos < 0)
   {
      PrintFormat("[%s] JSON 中没有可绘制的 segments 字段: %s", slotName, fileName);
      return false;
   }

   int bpos = StringFind(json, "[", segPos);
   int epos = StringFind(json, "]", bpos);
   if(bpos < 0 || epos < 0)
   {
      PrintFormat("[%s] segments 数组格式错误: %s", slotName, fileName);
      return false;
   }

   string inner = StringSubstr(json, bpos + 1, epos - bpos - 1);

   // ---- 增量更新：按索引对比，只改变化的部分 ----
   int p = 0;
   int created = 0;
   int updated = 0;
   int skipped = 0;
   while(true)
   {
      int ostart = StringFind(inner, "{", p);
      if(ostart < 0) break;
      int oend = StringFind(inner, "}", ostart);
      if(oend < 0) break;
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;

      string t1s = GetJsonValue(obj, "t1");
      string p1s = GetJsonValue(obj, "p1");
      string t2s = GetJsonValue(obj, "t2");
      string p2s = GetJsonValue(obj, "p2");

      datetime dt1 = ParseDateTime(t1s);
      datetime dt2 = ParseDateTime(t2s);
      if(dt1 == 0 || dt2 == 0)
      {
         PrintFormat("[%s] 跳过：时间解析失败 t1='%s' t2='%s' (文件=%s)", slotName, t1s, t2s, fileName);
         continue;
      }

      double p1 = (p1s == "" ? 0.0 : StringToDouble(p1s));
      double p2 = (p2s == "" ? 0.0 : StringToDouble(p2s));
      bool isSure = JsonBoolValue(obj, "is_sure", true);
      ENUM_LINE_STYLE resolvedLineStyle = isSure ? lineStyle : IncompleteLineStyle;
      int resolvedLineWidth = isSure ? lineWidth : MathMax(1, IncompleteLineWidth);

      string objName = actualPrefix + IntegerToString(created);
      int exists = ObjectFind(0, objName);

      if(exists >= 0)
      {
         // 对象已存在：检查坐标是否变化，变化才更新
         datetime curT1 = GetObjectPointTime(objName, 0);
         datetime curT2 = GetObjectPointTime(objName, 1);
         double curP1 = GetObjectPointPrice(objName, 0);
         double curP2 = GetObjectPointPrice(objName, 1);

         bool coordsMatch = (curT1 == dt1 && curT2 == dt2
                             && SamePrice(curP1, p1)
                             && SamePrice(curP2, p2));

         if(!coordsMatch)
         {
            SetObjectPoint(objName, 0, dt1, p1);
            SetObjectPoint(objName, 1, dt2, p2);
            updated++;
         }

         // 样式属性（基于 is_sure 可能变化）
         int curColor = (int)ObjectGetInteger(0, objName, OBJPROP_COLOR);
         int curWidth = (int)ObjectGetInteger(0, objName, OBJPROP_WIDTH);
         int curStyle = (int)ObjectGetInteger(0, objName, OBJPROP_STYLE);
         if(curColor != (int)lineColor)
            ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         if(curWidth != resolvedLineWidth)
            ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedLineWidth);
         if(curStyle != (int)resolvedLineStyle)
            ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedLineStyle);

         if(coordsMatch && curColor == (int)lineColor && curWidth == resolvedLineWidth && curStyle == (int)resolvedLineStyle)
            skipped++;
      }
      else
      {
         // 对象不存在：创建新对象
         if(!ObjectCreate(0, objName, OBJ_TREND, 0, dt1, p1, dt2, p2))
         {
            PrintFormat("[%s] 创建对象失败: %s, err=%d", slotName, objName, GetLastError());
            continue;
         }

         ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedLineWidth);
         ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedLineStyle);
         ObjectSetInteger(0, objName, OBJPROP_RAY_RIGHT, false);
         ObjectSetInteger(0, objName, OBJPROP_SELECTABLE, false);
         ObjectSetInteger(0, objName, OBJPROP_HIDDEN, false);
      }

      created++;
   }

   // 删除多余对象（JSON中已不存在的段）
   int deleted = 0;
   for(int i = created; ; i++)
   {
      string objName = actualPrefix + IntegerToString(i);
      if(ObjectFind(0, objName) < 0)
         break;
      ObjectDelete(0, objName);
      deleted++;
   }

   if(revision != "")
      lastRevision = revision;

   WriteSlotMeta(metaName, renderFingerprint, revision, created);

   PrintFormat("[%s] 绘制完成（总数=%d 新建=%d 更新=%d 跳过=%d 删除=%d 文件=%s）",
               slotName, created, created - updated - skipped, updated, skipped, deleted, fileName);
   return true;
}


bool ShouldRenderBspAction(string action)
{
   action = Trim(action);
   if(action == "enter")
      return ShowBspEnterSignals;
   if(action == "prepare")
      return ShowBspPrepareSignals;
   if(action == "wait")
      return ShowBspWaitSignals;
   return false;
}

string ResolveBspSide(string side, string eventType)
{
   side = Trim(side);
   if(side == "buy" || side == "sell")
      return side;
   if(StringFind(eventType, "buy") >= 0)
      return "buy";
   if(StringFind(eventType, "sell") >= 0)
      return "sell";
   return "";
}

color ResolveBspColor(string side, string action)
{
   if(side == "buy")
      return BspBuyColor;
   if(side == "sell")
      return BspSellColor;
   if(action == "prepare")
      return BspPrepareColor;
   return clrWhite;
}

string BspActionLabel(string action)
{
   if(action == "enter")
      return "进";
   if(action == "prepare")
      return "备";
   if(action == "wait")
      return "等";
   return action;
}

string BspSideLabel(string side)
{
   if(side == "buy")
      return "买";
   if(side == "sell")
      return "卖";
   return side;
}

string BspEventTypeLabel(string eventType)
{
   eventType = Trim(eventType);
   if(eventType == "third_buy")
      return "三买";
   if(eventType == "third_sell")
      return "三卖";
   if(eventType == "second_buy")
      return "二买";
   if(eventType == "second_sell")
      return "二卖";
   if(eventType == "first_buy_divergence")
      return "一买背";
   if(eventType == "first_sell_divergence")
      return "一卖背";
   if(eventType == "center_below_zd_buy")
      return "中枢下买";
   if(eventType == "center_above_zg_sell")
      return "中枢上卖";
   return eventType;
}

string BspL0Label(string l0Name)
{
   l0Name = Trim(l0Name);
   if(StringFind(l0Name, "seg") == 0)
      return StringSubstr(l0Name, 3);
   return l0Name;
}

bool SetIntegerPropertyIfDifferent(string objName, ENUM_OBJECT_PROPERTY_INTEGER propertyId, long value)
{
   long currentValue = ObjectGetInteger(0, objName, propertyId);
   if(currentValue == value)
      return false;
   ObjectSetInteger(0, objName, propertyId, value);
   return true;
}

bool SetStringPropertyIfDifferent(string objName, ENUM_OBJECT_PROPERTY_STRING propertyId, string value)
{
   string currentValue = ObjectGetString(0, objName, propertyId);
   if(currentValue == value)
      return false;
   ObjectSetString(0, objName, propertyId, value);
   return true;
}

void UpsertBspArrow(
   string arrowName,
   datetime anchorTime,
   double arrowPrice,
   int arrowCode,
   color markerColor,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   if(ObjectFind(0, arrowName) < 0)
   {
      if(!ObjectCreate(0, arrowName, OBJ_ARROW, 0, anchorTime, arrowPrice))
      {
         PrintFormat("[BSP] 创建箭头失败: %s, err=%d", arrowName, GetLastError());
         return;
      }

      ObjectSetInteger(0, arrowName, OBJPROP_ARROWCODE, arrowCode);
      ObjectSetInteger(0, arrowName, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, arrowName, OBJPROP_WIDTH, BspArrowSize);
      ObjectSetInteger(0, arrowName, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, arrowName, OBJPROP_HIDDEN, false);
      newObjects++;
      return;
   }

   bool changed = false;
   changed = SetObjectPointIfDifferent(arrowName, 0, anchorTime, arrowPrice) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_ARROWCODE, arrowCode) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_COLOR, markerColor) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_WIDTH, BspArrowSize) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_SELECTABLE, false) || changed;
   changed = SetIntegerPropertyIfDifferent(arrowName, OBJPROP_HIDDEN, false) || changed;

   if(changed)
      updatedObjects++;
   else
      skippedObjects++;
}

void UpsertBspText(
   string textName,
   datetime anchorTime,
   double textPrice,
   string labelText,
   color markerColor,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   if(ObjectFind(0, textName) < 0)
   {
      if(!ObjectCreate(0, textName, OBJ_TEXT, 0, anchorTime, textPrice))
      {
         PrintFormat("[BSP] 创建文字失败: %s, err=%d", textName, GetLastError());
         return;
      }

      ObjectSetString(0, textName, OBJPROP_TEXT, labelText);
      ObjectSetString(0, textName, OBJPROP_FONT, "Arial");
      ObjectSetInteger(0, textName, OBJPROP_FONTSIZE, BspTextFontSize);
      ObjectSetInteger(0, textName, OBJPROP_COLOR, markerColor);
      ObjectSetInteger(0, textName, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, textName, OBJPROP_HIDDEN, false);
      newObjects++;
      return;
   }

   bool changed = false;
   changed = SetObjectPointIfDifferent(textName, 0, anchorTime, textPrice) || changed;
   changed = SetStringPropertyIfDifferent(textName, OBJPROP_TEXT, labelText) || changed;
   changed = SetStringPropertyIfDifferent(textName, OBJPROP_FONT, "Arial") || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_FONTSIZE, BspTextFontSize) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_COLOR, markerColor) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_SELECTABLE, false) || changed;
   changed = SetIntegerPropertyIfDifferent(textName, OBJPROP_HIDDEN, false) || changed;

   if(changed)
      updatedObjects++;
   else
      skippedObjects++;
}

int DeleteStaleBspObjects(string actualPrefix, int renderedSignalCount)
{
   int deleted = 0;
   string arrowHead = actualPrefix + "arrow_";
   string textHead = actualPrefix + "text_";

   int total = ObjectsTotal(0);
   for(int i = total - 1; i >= 0; i--)
   {
      string objName = ObjectName(0, i);
      int objectIndex = IndexedObjectSuffix(objName, arrowHead);
      if(objectIndex < 0)
         objectIndex = IndexedObjectSuffix(objName, textHead);

      if(objectIndex >= renderedSignalCount)
      {
         ObjectDelete(0, objName);
         deleted++;
      }
   }
   return deleted;
}

int DrawBspEventObjectsFromArray(
   string inner,
   string actualPrefix,
   int renderedSignalCount,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   int p = 0;
   while(true)
   {
      int ostart = StringFind(inner, "{", p);
      if(ostart < 0)
         break;
      int oend = FindMatchingJsonChar(inner, ostart, 123, 125);
      if(oend < 0)
         break;
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;

      string action = Trim(GetJsonValue(obj, "entry_action"));
      if(!ShouldRenderBspAction(action))
         continue;

      string eventType = Trim(GetJsonValue(obj, "event_type"));
      string side = ResolveBspSide(GetJsonValue(obj, "event_side"), eventType);
      if(side != "buy" && side != "sell")
         continue;

      string timeText = GetJsonValue(obj, "anchor_time");
      string priceText = GetJsonValue(obj, "anchor_price");
      datetime anchorTime = ParseDateTime(timeText);
      double anchorPrice = (priceText == "" ? 0.0 : StringToDouble(priceText));
      if(anchorTime == 0 || anchorPrice == 0.0)
         continue;

      double sideShift = (side == "buy" ? -1.0 : 1.0);
      double arrowPrice = anchorPrice + sideShift * BspArrowOffsetPoints * _Point;
      double textPrice = anchorPrice + sideShift * BspTextOffsetPoints * _Point;
      color markerColor = ResolveBspColor(side, action);
      int arrowCode = (side == "buy" ? 233 : 234);

      string arrowName = actualPrefix + "arrow_" + IntegerToString(renderedSignalCount);
      UpsertBspArrow(arrowName, anchorTime, arrowPrice, arrowCode, markerColor, newObjects, updatedObjects, skippedObjects);

      string labelText = BspSideLabel(side) + "·" + BspActionLabel(action) + "·" + BspEventTypeLabel(eventType);
      string l0Name = GetJsonValue(obj, "anchor_l0_segment_name");
      if(StringLen(l0Name) > 0)
         labelText += "·" + BspL0Label(l0Name);

      string textName = actualPrefix + "text_" + IntegerToString(renderedSignalCount);
      UpsertBspText(textName, anchorTime, textPrice, labelText, markerColor, newObjects, updatedObjects, skippedObjects);

      renderedSignalCount++;
   }
   return renderedSignalCount;
}

int DrawBspRecentCaseObjects(
   string casesInner,
   string actualPrefix,
   int renderedSignalCount,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   int p = 0;
   int consumedCases = 0;
   int maxCases = MathMax(1, BspDisplayCaseCount);
   while(consumedCases < maxCases)
   {
      int ostart = StringFind(casesInner, "{", p);
      if(ostart < 0)
         break;
      int oend = FindMatchingJsonChar(casesInner, ostart, 123, 125);
      if(oend < 0)
         break;
      string caseObj = StringSubstr(casesInner, ostart + 1, oend - ostart - 1);
      p = oend + 1;
      consumedCases++;

      string eventInner = ExtractJsonArrayByKey(caseObj, "l0_event_analysis");
      if(StringLen(eventInner) > 0)
         renderedSignalCount = DrawBspEventObjectsFromArray(eventInner, actualPrefix, renderedSignalCount, newObjects, updatedObjects, skippedObjects);
   }
   return renderedSignalCount;
}

bool DrawBspSignalsFromJson()
{
   string actualPrefix = BuildSlotPrefix(BspPrefix, "BSP");
   if(!ShowBspSignals)
   {
      DeleteOldPrefixedObjects(actualPrefix);
      g_lastBspSignature = "";
      return true;
   }

   string fileName = ResolveBspFlowJsonFileName();
   if(StringLen(fileName) == 0)
      return false;

   string json = "";
   if(!ReadJsonFileText(fileName, json))
   {
      PrintFormat("[BSP] bsp flow JSON open failed: %s", fileName);
      return false;
   }

   json = Trim(json);
   if(StringLen(json) == 0)
   {
      PrintFormat("[BSP] bsp flow JSON is empty: %s", fileName);
      return false;
   }

   string signature = fileName + "|" + IntegerToString(StringLen(json)) + "|" + IntegerToString(SimpleTextChecksum(json));
   if(signature == g_lastBspSignature)
      return false;

   string status = GetJsonValue(json, "status");
   if(status != "ok")
   {
      DeleteOldPrefixedObjects(actualPrefix);
      g_lastBspSignature = signature;
      PrintFormat("[BSP] bsp flow status=%s file=%s", status, fileName);
      return true;
   }

   int renderedSignals = 0;
   int newObjects = 0;
   int updatedObjects = 0;
   int skippedObjects = 0;
   string recentCases = ExtractJsonArrayByKey(json, "recent_cases");
   if(StringLen(recentCases) > 0)
      renderedSignals = DrawBspRecentCaseObjects(recentCases, actualPrefix, renderedSignals, newObjects, updatedObjects, skippedObjects);
   else
   {
      string selectedCase = ExtractJsonObjectByKey(json, "selected_case");
      string inner = "";
      if(StringLen(selectedCase) > 0)
         inner = ExtractJsonArrayByKey(selectedCase, "l0_event_analysis");
      if(StringLen(inner) == 0)
         inner = ExtractJsonArrayByKey(json, "l0_event_analysis");
      renderedSignals = DrawBspEventObjectsFromArray(inner, actualPrefix, renderedSignals, newObjects, updatedObjects, skippedObjects);
   }

   int deletedObjects = DeleteStaleBspObjects(actualPrefix, renderedSignals);
   g_lastBspSignature = signature;
   PrintFormat("[BSP] rendered %d signals from %s (new=%d updated=%d skipped=%d deleted=%d)",
               renderedSignals, fileName, newObjects, updatedObjects, skippedObjects, deletedObjects);
   return true;
}



string BuildDisplayObjectPrefix(string basePrefix, string slotName)
{
   string prefix = Trim(basePrefix);
   if(StringLen(prefix) == 0)
      prefix = slotName + "_";
   return prefix + slotName + "_";
}

void UpsertCenterRect(string name, datetime startTime, datetime endTime, double zd, double zg, color borderColor, int borderWidth, ENUM_LINE_STYLE lineStyle)
{
   if(ObjectFind(0, name) < 0)
   {
      if(!ObjectCreate(0, name, OBJ_RECTANGLE, 0, startTime, zg, endTime, zd))
      {
         PrintFormat("[CENTER] create rectangle failed: %s err=%d", name, GetLastError());
         return;
      }
   }
   else
   {
      SetObjectPointIfDifferent(name, 0, startTime, zg);
      SetObjectPointIfDifferent(name, 1, endTime, zd);
   }
   ObjectSetInteger(0, name, OBJPROP_COLOR, borderColor);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, borderWidth);
   ObjectSetInteger(0, name, OBJPROP_STYLE, lineStyle);
   ObjectSetInteger(0, name, OBJPROP_FILL, false);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, false);
}

void UpsertCenterLabel(string name, string text, datetime labelTime, double labelPrice, color labelColor, int fontSize)
{
   if(ObjectFind(0, name) < 0)
   {
      if(!ObjectCreate(0, name, OBJ_TEXT, 0, labelTime, labelPrice))
      {
         PrintFormat("[CENTER] create label failed: %s err=%d", name, GetLastError());
         return;
      }
   }
   else
      SetObjectPointIfDifferent(name, 0, labelTime, labelPrice);
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ObjectSetString(0, name, OBJPROP_FONT, "Arial");
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, fontSize);
   ObjectSetInteger(0, name, OBJPROP_COLOR, labelColor);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, false);
}

int DeleteStalePairObjects(string prefix, int renderedCount)
{
   int deleted = 0;
   int total = ObjectsTotal(0, 0, -1);
   for(int objectPos = total - 1; objectPos >= 0; objectPos--)
   {
      string name = ObjectName(0, objectPos, 0, -1);
      if(StringFind(name, prefix) != 0)
         continue;
      string suffix = StringSubstr(name, StringLen(prefix));
      bool isRect = StringFind(suffix, "rect_") == 0;
      bool isLabel = StringFind(suffix, "label_") == 0;
      if(!isRect && !isLabel)
         continue;
      int tokenLength = isRect ? 5 : 6;
      int objectIndex = (int)StringToInteger(StringSubstr(suffix, tokenLength));
      if(objectIndex >= renderedCount && ObjectDelete(0, name))
         deleted++;
   }
   return deleted;
}

bool DrawCentersFromDisplaySlot(const string displayJson, const string slotName, const string prefix, bool enabled, color borderColor, int borderWidth, ENUM_LINE_STYLE lineStyle, bool showLabels, int labelFontSize)
{
   string actualPrefix = BuildDisplayObjectPrefix(prefix, slotName);
   if(!enabled)
   {
      DeleteStalePairObjects(actualPrefix, 0);
      return true;
   }
   string centersObj = ExtractJsonObjectByKey(displayJson, "centers");
   if(StringLen(centersObj) == 0)
      return DeleteStalePairObjects(actualPrefix, 0) > 0;
   string inner = ExtractJsonArrayByKey(centersObj, slotName);
   if(StringLen(inner) == 0)
      return DeleteStalePairObjects(actualPrefix, 0) > 0;

   int p = 0;
   int rendered = 0;
   while(true)
   {
      int ostart = StringFind(inner, "{", p);
      if(ostart < 0) break;
      int oend = FindMatchingJsonChar(inner, ostart, 123, 125);
      if(oend < 0) break;
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;
      datetime startTime = ParseDateTime(GetJsonValue(obj, "start_time"));
      datetime endTime = ParseDateTime(GetJsonValue(obj, "end_time"));
      double zd = StringToDouble(GetJsonValue(obj, "zd"));
      double zg = StringToDouble(GetJsonValue(obj, "zg"));
      if(startTime == 0 || endTime == 0 || zd == 0.0 || zg == 0.0)
         continue;
      string rectName = actualPrefix + "rect_" + IntegerToString(rendered);
      UpsertCenterRect(rectName, startTime, endTime, zd, zg, borderColor, borderWidth, lineStyle);
      if(showLabels)
      {
         string labelName = actualPrefix + "label_" + IntegerToString(rendered);
         string labelText = slotName + " center " + GetJsonValue(obj, "center_idx");
         UpsertCenterLabel(labelName, labelText, startTime, zg, borderColor, labelFontSize);
      }
      else
         ObjectDelete(0, actualPrefix + "label_" + IntegerToString(rendered));
      rendered++;
   }
   int deleted = DeleteStalePairObjects(actualPrefix, rendered);
   PrintFormat("[%s centers] display rendered: total=%d deleted=%d", slotName, rendered, deleted);
   return true;
}

bool DrawEaSignalFromDisplayJson(const string displayJson, const string displayFileName)
{
   string actualPrefix = BuildDisplayObjectPrefix(EaPrefix, "EA");
   if(!ShowEaSignal)
   {
      DeleteStaleBspObjects(actualPrefix, 0);
      return true;
   }
   string eaObj = ExtractJsonObjectByKey(displayJson, "ea_signal");
   if(StringLen(eaObj) == 0)
      return false;
   string status = GetJsonValue(eaObj, "status");
   if(status != "ok")
   {
      DeleteStaleBspObjects(actualPrefix, 0);
      return true;
   }
   string sig = ExtractJsonObjectByKey(eaObj, "signal");
   if(StringLen(sig) == 0)
      return false;
   string side = ResolveBspSide(GetJsonValue(sig, "side"), GetJsonValue(sig, "setup_type"));
   string action = Trim(GetJsonValue(sig, "action"));
   if((side != "buy" && side != "sell") || action != "enter")
   {
      DeleteStaleBspObjects(actualPrefix, 0);
      return true;
   }
   datetime anchorTime = ParseDateTime(GetJsonValue(sig, "anchor_time"));
   double anchorPrice = StringToDouble(GetJsonValue(sig, "anchor_price"));
   if(anchorTime == 0 || anchorPrice == 0.0)
      return false;
   int newObjects = 0, updatedObjects = 0, skippedObjects = 0;
   double sideShift = (side == "buy" ? -1.0 : 1.0);
   double arrowPrice = anchorPrice + sideShift * BspArrowOffsetPoints * _Point;
   double textPrice = anchorPrice + sideShift * BspTextOffsetPoints * _Point;
   color markerColor = (side == "buy" ? EaBuyColor : EaSellColor);
   int arrowCode = (side == "buy" ? 233 : 234);
   UpsertBspArrow(actualPrefix + "arrow_0", anchorTime, arrowPrice, arrowCode, markerColor, newObjects, updatedObjects, skippedObjects);
   UpsertBspText(actualPrefix + "text_0", anchorTime, textPrice, "EA " + BspSideLabel(side) + " " + GetJsonValue(sig, "setup_type"), markerColor, newObjects, updatedObjects, skippedObjects);
   DeleteStaleBspObjects(actualPrefix, 1);
   PrintFormat("[EA] display rendered from %s", displayFileName);
   return true;
}

string ResolveDisplayJsonFileName()
{
   return ResolveFallbackJsonFileName(ResolveJsonFileName(DisplayJsonFileName));
}

bool DrawSegmentsFromDisplaySlot(
   const string displayJson,
   const string displayFileName,
   const string slotName,
   const string prefix,
   const color lineColor,
   const int lineWidth,
   const ENUM_LINE_STYLE lineStyle,
   string &lastRevision)
{
   string segmentsObj = ExtractJsonObjectByKey(displayJson, "segments");
   if(StringLen(segmentsObj) == 0)
   {
      PrintFormat("[%s] display JSON has no segments object: %s", slotName, displayFileName);
      return false;
   }
   string inner = ExtractJsonArrayByKey(segmentsObj, slotName);
   if(StringLen(inner) == 0)
   {
      PrintFormat("[%s] display JSON has no segment array: %s", slotName, displayFileName);
      return false;
   }

   string actualPrefix = BuildSlotPrefix(prefix, slotName);
   string metaName = BuildMetaObjectName(actualPrefix, slotName);
   string renderFingerprint = BuildRenderStateFingerprint(displayFileName, actualPrefix, lineColor, lineWidth, lineStyle);
   string revision = GetJsonValue(displayJson, "revision");

   string cachedFingerprint = "";
   string cachedRevision = "";
   int cachedObjectCount = 0;
   bool hasMeta = TryReadSlotMeta(metaName, cachedFingerprint, cachedRevision, cachedObjectCount);
   if(revision != "" && hasMeta && cachedFingerprint == renderFingerprint && cachedRevision == revision)
   {
      if(TrustCachedObjectsOnSwitch || SlotObjectsExist(actualPrefix, cachedObjectCount))
      {
         lastRevision = revision;
         return false;
      }
   }

   int p = 0;
   int created = 0;
   int updated = 0;
   int skipped = 0;
   while(true)
   {
      int ostart = StringFind(inner, "{", p);
      if(ostart < 0) break;
      int oend = StringFind(inner, "}", ostart);
      if(oend < 0) break;
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;

      string t1s = GetJsonValue(obj, "t1");
      string p1s = GetJsonValue(obj, "p1");
      string t2s = GetJsonValue(obj, "t2");
      string p2s = GetJsonValue(obj, "p2");
      datetime dt1 = ParseDateTime(t1s);
      datetime dt2 = ParseDateTime(t2s);
      if(dt1 == 0 || dt2 == 0)
         continue;

      double p1v = (p1s == "" ? 0.0 : StringToDouble(p1s));
      double p2v = (p2s == "" ? 0.0 : StringToDouble(p2s));
      bool isSure = JsonBoolValue(obj, "is_sure", true);
      ENUM_LINE_STYLE resolvedLineStyle = isSure ? lineStyle : IncompleteLineStyle;
      int resolvedLineWidth = isSure ? lineWidth : MathMax(1, IncompleteLineWidth);
      string objName = actualPrefix + IntegerToString(created);

      if(ObjectFind(0, objName) >= 0)
      {
         datetime curT1 = GetObjectPointTime(objName, 0);
         datetime curT2 = GetObjectPointTime(objName, 1);
         double curP1 = GetObjectPointPrice(objName, 0);
         double curP2 = GetObjectPointPrice(objName, 1);
         bool coordsMatch = (curT1 == dt1 && curT2 == dt2 && SamePrice(curP1, p1v) && SamePrice(curP2, p2v));
         if(!coordsMatch)
         {
            SetObjectPoint(objName, 0, dt1, p1v);
            SetObjectPoint(objName, 1, dt2, p2v);
            updated++;
         }
         int curColor = (int)ObjectGetInteger(0, objName, OBJPROP_COLOR);
         int curWidth = (int)ObjectGetInteger(0, objName, OBJPROP_WIDTH);
         int curStyle = (int)ObjectGetInteger(0, objName, OBJPROP_STYLE);
         if(curColor != (int)lineColor) ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         if(curWidth != resolvedLineWidth) ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedLineWidth);
         if(curStyle != (int)resolvedLineStyle) ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedLineStyle);
         if(coordsMatch && curColor == (int)lineColor && curWidth == resolvedLineWidth && curStyle == (int)resolvedLineStyle)
            skipped++;
      }
      else
      {
         if(!ObjectCreate(0, objName, OBJ_TREND, 0, dt1, p1v, dt2, p2v))
         {
            PrintFormat("[%s] create object failed: %s, err=%d", slotName, objName, GetLastError());
            continue;
         }
         ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedLineWidth);
         ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedLineStyle);
         ObjectSetInteger(0, objName, OBJPROP_RAY_RIGHT, false);
         ObjectSetInteger(0, objName, OBJPROP_SELECTABLE, false);
         ObjectSetInteger(0, objName, OBJPROP_HIDDEN, false);
      }
      created++;
   }

   int deleted = 0;
   for(int i = created; ; i++)
   {
      string objName = actualPrefix + IntegerToString(i);
      if(ObjectFind(0, objName) < 0) break;
      ObjectDelete(0, objName);
      deleted++;
   }

   if(revision != "") lastRevision = revision;
   WriteSlotMeta(metaName, renderFingerprint, revision, created);
   PrintFormat("[%s] display rendered (total=%d updated=%d skipped=%d deleted=%d file=%s)", slotName, created, updated, skipped, deleted, displayFileName);
   return true;
}


int DrawBspLiveDisplayObject(
   string json,
   string objectKey,
   string sourceLabel,
   string actualPrefix,
   int renderedSignalCount,
   int &newObjects,
   int &updatedObjects,
   int &skippedObjects)
{
   string obj = ExtractJsonObjectByKey(json, objectKey);
   if(StringLen(obj) == 0)
      return renderedSignalCount;

   string action = Trim(GetJsonValue(obj, "action"));
   string setupType = Trim(GetJsonValue(obj, "setup_type"));
   string side = ResolveBspSide(GetJsonValue(obj, "side"), setupType);
   if(side != "buy" && side != "sell")
      return renderedSignalCount;
   if(action == "none" || StringLen(action) == 0)
      return renderedSignalCount;
   if(!ShouldRenderBspAction(action))
      return renderedSignalCount;

   string timeText = GetJsonValue(obj, "anchor_time");
   string priceText = GetJsonValue(obj, "anchor_price");
   datetime anchorTime = ParseDateTime(timeText);
   double anchorPrice = (priceText == "" ? 0.0 : StringToDouble(priceText));
   if(anchorTime == 0 || anchorPrice == 0.0)
      return renderedSignalCount;

   double sideShift = (side == "buy" ? -1.0 : 1.0);
   double arrowPrice = anchorPrice + sideShift * BspArrowOffsetPoints * _Point;
   double textPrice = anchorPrice + sideShift * BspTextOffsetPoints * _Point;
   color markerColor = ResolveBspColor(side, action);
   int arrowCode = (side == "buy" ? 233 : 234);

   string arrowName = actualPrefix + "arrow_" + IntegerToString(renderedSignalCount);
   UpsertBspArrow(arrowName, anchorTime, arrowPrice, arrowCode, markerColor, newObjects, updatedObjects, skippedObjects);

   string labelText = sourceLabel + " " + BspSideLabel(side) + " " + BspActionLabel(action) + " " + BspEventTypeLabel(setupType);
   string segName = GetJsonValue(obj, "segment_name");
   if(StringLen(segName) > 0)
      labelText += " " + BspL0Label(segName);
   string textName = actualPrefix + "text_" + IntegerToString(renderedSignalCount);
   UpsertBspText(textName, anchorTime, textPrice, labelText, markerColor, newObjects, updatedObjects, skippedObjects);
   return renderedSignalCount + 1;
}

bool DrawBspSignalsFromDisplayJson(const string displayJson, const string displayFileName)
{
   string actualPrefix = BuildSlotPrefix(BspPrefix, "BSP");
   if(!ShowBspSignals)
   {
      DeleteStaleBspObjects(actualPrefix, 0);
      g_lastBspSignature = "";
      return true;
   }

   string bspObj = ExtractJsonObjectByKey(displayJson, "bsp_live");
   if(StringLen(bspObj) == 0)
      return false;

   string signature = displayFileName + "|" + GetJsonValue(displayJson, "revision") + "|bsp";
   if(signature == g_lastBspSignature)
      return false;

   string status = GetJsonValue(bspObj, "status");
   if(status != "ok")
   {
      DeleteStaleBspObjects(actualPrefix, 0);
      g_lastBspSignature = signature;
      PrintFormat("[BSP] display status=%s file=%s", status, displayFileName);
      return true;
   }

   int renderedSignals = 0;
   int newObjects = 0;
   int updatedObjects = 0;
   int skippedObjects = 0;
   renderedSignals = DrawBspLiveDisplayObject(bspObj, "latest_bsp", "BSP-LAST", actualPrefix, renderedSignals, newObjects, updatedObjects, skippedObjects);
   renderedSignals = DrawBspLiveDisplayObject(bspObj, "current_signal", "BSP-NOW", actualPrefix, renderedSignals, newObjects, updatedObjects, skippedObjects);
   int deletedObjects = DeleteStaleBspObjects(actualPrefix, renderedSignals);
   g_lastBspSignature = signature;
   PrintFormat("[BSP] display rendered %d signals from %s (new=%d updated=%d skipped=%d deleted=%d)", renderedSignals, displayFileName, newObjects, updatedObjects, skippedObjects, deletedObjects);
   return true;
}

bool DrawAllSegments()
{
   string displayFileName = ResolveDisplayJsonFileName();
   string displayJson = "";
   if(!ReadJsonFileText(displayFileName, displayJson))
   {
      PrintFormat("[DISPLAY] cannot open JSON file: %s", displayFileName);
      return false;
   }
   displayJson = Trim(displayJson);
   if(StringLen(displayJson) == 0)
   {
      PrintFormat("[DISPLAY] JSON file is empty: %s", displayFileName);
      return false;
   }
   if(GetJsonValue(displayJson, "schema_version") != "mt5_display_v1")
   {
      PrintFormat("[DISPLAY] schema_version mismatch: %s", displayFileName);
      return false;
   }

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, false);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, false);

   bool refreshed = false;
   refreshed = DrawSegmentsFromDisplaySlot(displayJson, displayFileName, "L0", Prefix1, DefaultColor1, LineWidth1, LineStyle1, g_lastRevision1) || refreshed;
   refreshed = DrawSegmentsFromDisplaySlot(displayJson, displayFileName, "L1", Prefix2, DefaultColor2, LineWidth2, LineStyle2, g_lastRevision2) || refreshed;
   refreshed = DrawSegmentsFromDisplaySlot(displayJson, displayFileName, "L2", Prefix3, DefaultColor3, LineWidth3, LineStyle3, g_lastRevision3) || refreshed;
   refreshed = DrawCentersFromDisplaySlot(displayJson, "L1", L1CenterPrefix, ShowL1Centers, L1CenterColor, L1CenterBorderWidth, L1CenterStyle, ShowL1CenterLabels, L1CenterLabelFontSize) || refreshed;
   refreshed = DrawCentersFromDisplaySlot(displayJson, "L2", L2CenterPrefix, ShowL2Centers, L2CenterColor, L2CenterBorderWidth, L2CenterStyle, ShowL2CenterLabels, L2CenterLabelFontSize) || refreshed;
   refreshed = DrawBspSignalsFromDisplayJson(displayJson, displayFileName) || refreshed;
   refreshed = DrawEaSignalFromDisplayJson(displayJson, displayFileName) || refreshed;

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);

   if(refreshed)
      ChartRedraw();
   return refreshed;
}

//+------------------------------------------------------------------+
//| 初始化                                                           |
//+------------------------------------------------------------------+
int OnInit()
{
   DrawAllSegments();
   if(RefreshSeconds > 0)
      EventSetTimer(RefreshSeconds);
   return INIT_SUCCEEDED;
}

//+------------------------------------------------------------------+
//| OnCalculate (每个 tick 触发)                                      |
//+------------------------------------------------------------------+
int OnCalculate(const int rates_total,
                const int prev_calculated,
                const datetime &time[],
                const double &open[],
                const double &high[],
                const double &low[],
                const double &close[],
                const long &tick_volume[],
                const long &volume[],
                const int &spread[])
{
   return rates_total;
}

//+------------------------------------------------------------------+
//| 定时器处理：按设置周期定期刷新 JSON 并绘制                         |
//+------------------------------------------------------------------+
void OnTimer()
{
   DrawAllSegments();
}

//+------------------------------------------------------------------+
//| 反初始化：取消定时器                                              |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   EventKillTimer();
}
//+------------------------------------------------------------------+
