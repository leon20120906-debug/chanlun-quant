//+------------------------------------------------------------------+
//| DrawChanSidepathL0L4.mq5                                               |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_plots 0

input bool   ShowL0 = true;
input string JsonFileName1 = "{SYMBOL}_KL_TYPE_K_1M_L0_sidepath_mt5.json";
input string Prefix1       = "sidepath_l0_";
input color  DefaultColor1 = clrSilver;
input int    LineWidth1    = 1;
input ENUM_LINE_STYLE LineStyle1 = STYLE_SOLID;

input bool   ShowL1 = true;
input string JsonFileName2 = "{SYMBOL}_KL_TYPE_K_1M_L1_sidepath_mt5.json";
input string Prefix2       = "sidepath_l1_";
input color  DefaultColor2 = clrYellow;
input int    LineWidth2    = 2;
input ENUM_LINE_STYLE LineStyle2 = STYLE_SOLID;

input bool   ShowL2 = true;
input string JsonFileName3 = "{SYMBOL}_KL_TYPE_K_1M_L2_sidepath_mt5.json";
input string Prefix3       = "sidepath_l2_";
input color  DefaultColor3 = clrWhite;
input int    LineWidth3    = 3;
input ENUM_LINE_STYLE LineStyle3 = STYLE_SOLID;


input bool   ShowL3 = true;
input string JsonFileName4 = "{SYMBOL}_KL_TYPE_K_1M_L3_sidepath_mt5.json";
input string Prefix4       = "sidepath_l3_";
input color  DefaultColor4 = clrOrange;
input int    LineWidth4    = 4;
input ENUM_LINE_STYLE LineStyle4 = STYLE_SOLID;

input bool   ShowL4 = true;
input string JsonFileName5 = "{SYMBOL}_KL_TYPE_K_1M_L4_sidepath_mt5.json";
input string Prefix5       = "sidepath_l4_";
input color  DefaultColor5 = clrMagenta;
input int    LineWidth5    = 5;
input ENUM_LINE_STYLE LineStyle5 = STYLE_SOLID;

input ENUM_LINE_STYLE IncompleteLineStyle = STYLE_DASH;
input int    IncompleteLineWidth = 1;

const bool   ShowBspSignals        = false; // hard-retired; reconnect only through a new official contract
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

input bool   UseFullHistoryL0L1 = false;
input int    RefreshSeconds = 30;
input bool   DeleteObjectsOnRemove = true;
// Fast period switching: when revision/fingerprint meta matches, trust existing
// chart objects instead of reading full MB-scale JSON and ObjectFind-ing every line.
input bool   TrustCachedObjectsOnSwitch = true;
input int    RevisionProbeBytes = 2048;
input int    QuickTailSegmentCount = 32;
input int    QuickTailReadBytes = 65536;
// 0 disables periodic full reconciliation. Initial load remains full.
input int    FullReconcileSeconds = 0;
input bool   RequireGenerationConsistency = true;
input string GenerationFileName = "{SYMBOL}_KL_TYPE_K_1M_sidepath_generation.json";
string g_lastRevision1 = "";
string g_lastRevision2 = "";
string g_lastRevision3 = "";
string g_lastRevision4 = "";
string g_lastRevision5 = "";
string g_lastBspSignature = "";
datetime g_lastFullReconcile1 = 0;
datetime g_lastFullReconcile2 = 0;
datetime g_lastFullReconcile3 = 0;
datetime g_lastFullReconcile4 = 0;
datetime g_lastFullReconcile5 = 0;
int g_drawStage = 0;
string g_cycleGenerationRevision = "";
string g_expectedRevision1 = "";
string g_expectedRevision2 = "";
string g_expectedRevision3 = "";
string g_expectedRevision4 = "";
string g_expectedRevision5 = "";
datetime g_lastGenerationWarning = 0;
int EffectiveRefreshSeconds()
{
   if(RefreshSeconds <= 0)
      return 0;
   // Existing chart templates may retain the old 1800-second input after an
   // EX5 update. Cap it so deployed instances still pick up new JSON quickly.
   return MathMin(RefreshSeconds, 30);
}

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

bool ReadJsonFileTail(string fileName, int maxBytes, string &jsonTail)
{
   jsonTail = "";
   int bytesToRead = MathMax(4096, maxBytes);
   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return false;

   int fileSize = (int)FileSize(handle);
   if(fileSize > 0)
   {
      int count = MathMin(fileSize, bytesToRead);
      FileSeek(handle, fileSize - count, SEEK_SET);
      jsonTail = FileReadString(handle, count);
   }
   FileClose(handle);
   return StringLen(jsonTail) > 0;
}

int CountCompleteJsonObjects(string text)
{
   int count = 0;
   int p = 0;
   while(true)
   {
      int ostart = StringFind(text, "{", p);
      if(ostart < 0) break;
      int oend = StringFind(text, "}", ostart);
      if(oend < 0) break;
      count++;
      p = oend + 1;
   }
   return count;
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
   string &lastRevision,
   datetime &lastFullReconcile)
{
   if(IsStopped())
      return false;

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
   string probeRevision = "";
   int probeExpectedCount = 0;
   string revisionProbe = "";
   if(ReadJsonFilePrefix(fileName, RevisionProbeBytes, revisionProbe))
   {
      probeRevision = GetJsonValue(revisionProbe, "revision");
      probeExpectedCount = (int)StringToInteger(GetJsonValue(revisionProbe, "segment_count"));
      string knownRevision = lastRevision;
      if(knownRevision == "" && hasMeta && cachedFingerprint == renderFingerprint)
         knownRevision = cachedRevision;
      if(probeRevision != "" && probeRevision == knownRevision)
      {
         if(TrustCachedObjectsOnSwitch || SlotObjectsExist(actualPrefix, cachedObjectCount))
         {
            lastRevision = probeRevision;
            return false;
         }
      }
   }

   string json = "";
   bool slotHasObjects = (ObjectFind(0, actualPrefix + "0") >= 0);
   // MT5 can delete indicator-owned meta labels during a timeframe switch
   // while preserving the trend-line objects. Existing lines are sufficient
   // to use the tail path; requiring meta/lastRevision caused a full JSON scan
   // and multi-second chart freeze on every period change.
   bool useTailRead = slotHasObjects && probeRevision != "" && probeExpectedCount > 0;
   if(useTailRead)
   {
      // FileSeek + FileReadString is unreliable for UTF-8 JSON on some MT5
      // builds. Read once, then parse only the small suffix; this still avoids
      // the expensive full segment-array scan and thousands of object checks.
      if(!ReadJsonFileText(fileName, json))
         return false;
      int tailChars = MathMin(16384, MathMax(4096, QuickTailReadBytes));
      if(StringLen(json) > tailChars)
         json = StringSubstr(json, StringLen(json) - tailChars);
   }
   else if(!ReadJsonFileText(fileName, json))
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

   string revision = useTailRead ? probeRevision : GetJsonValue(json, "revision");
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

   string inner = json;
   if(!useTailRead)
   {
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
      inner = StringSubstr(json, bpos + 1, epos - bpos - 1);
   }

   datetime now = TimeLocal();
   bool fullReconcile = !slotHasObjects;
   if(lastFullReconcile == 0)
      lastFullReconcile = now;
   if(!fullReconcile && FullReconcileSeconds > 0 && now - lastFullReconcile >= FullReconcileSeconds)
      fullReconcile = true;

   int expectedCount = useTailRead ? probeExpectedCount : (int)StringToInteger(GetJsonValue(json, "segment_count"));
   int quickStartIndex = 0;
   if(useTailRead)
      quickStartIndex = MathMax(0, expectedCount - CountCompleteJsonObjects(inner));
   else if(!fullReconcile && expectedCount > 0)
      quickStartIndex = MathMax(0, expectedCount - MathMax(1, QuickTailSegmentCount));

   // ---- 增量更新：按索引对比，只改变化的部分 ----
   int p = 0;
   int created = useTailRead ? quickStartIndex : 0;
   int newObjects = 0;
   int updated = 0;
   int skipped = 0;
   while(true)
   {
      if(IsStopped())
         return false;

      int ostart = StringFind(inner, "{", p);
      if(ostart < 0) break;
      int oend = StringFind(inner, "}", ostart);
      if(oend < 0) break;
      string obj = StringSubstr(inner, ostart + 1, oend - ostart - 1);
      p = oend + 1;

      if(created < quickStartIndex)
      {
         created++;
         continue;
      }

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
            // Abort when the chart rejects object creation; retrying the same name
            // for every remaining segment creates a severe log/CPU storm.
            return false;
         }

         ObjectSetInteger(0, objName, OBJPROP_COLOR, lineColor);
         ObjectSetInteger(0, objName, OBJPROP_WIDTH, resolvedLineWidth);
         ObjectSetInteger(0, objName, OBJPROP_STYLE, resolvedLineStyle);
         ObjectSetInteger(0, objName, OBJPROP_RAY_RIGHT, false);
         ObjectSetInteger(0, objName, OBJPROP_SELECTABLE, false);
         ObjectSetInteger(0, objName, OBJPROP_HIDDEN, false);
         newObjects++;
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
   if(fullReconcile)
      lastFullReconcile = now;

   WriteSlotMeta(metaName, renderFingerprint, revision, created);

   PrintFormat("[%s] 绘制完成（总数=%d 新建=%d 更新=%d 跳过=%d 删除=%d 文件=%s）",
               slotName, created, newObjects, updated, skipped, deleted, fileName);
   if(useTailRead)
      PrintFormat("[%s] tail fast path bytes=%d objects=%d", slotName, StringLen(inner), CountCompleteJsonObjects(inner));
   return newObjects > 0 || updated > 0 || deleted > 0;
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

void WarnGeneration(string message)
{
   datetime now = TimeCurrent();
   if(g_lastGenerationWarning == 0 || now - g_lastGenerationWarning >= 5)
   {
      PrintFormat("[SIDE_PATH_RUNTIME] GENERATION_WAIT symbol=%s reason=%s", _Symbol, message);
      g_lastGenerationWarning = now;
   }
}

string ProbeSlotRevision(const string slotName, const string templateText)
{
   string fileName = ResolveSlotJsonFileName(slotName, templateText);
   string prefix = "";
   if(!ReadJsonFilePrefix(fileName, RevisionProbeBytes, prefix))
      return "";
   return GetJsonValue(prefix, "revision");
}

string ExpectedRevisionForStage(int stage)
{
   if(stage == 0) return g_expectedRevision1;
   if(stage == 1) return g_expectedRevision2;
   if(stage == 2) return g_expectedRevision3;
   if(stage == 3) return g_expectedRevision4;
   if(stage == 4) return g_expectedRevision5;
   return "";
}

string ActualRevisionForStage(int stage)
{
   if(stage == 0) return ProbeSlotRevision("L0", JsonFileName1);
   if(stage == 1) return ProbeSlotRevision("L1", JsonFileName2);
   if(stage == 2) return ProbeSlotRevision("L2", JsonFileName3);
   if(stage == 3) return ProbeSlotRevision("L3", JsonFileName4);
   if(stage == 4) return ProbeSlotRevision("L4", JsonFileName5);
   return "";
}

bool PrepareGenerationCycle()
{
   if(!RequireGenerationConsistency)
      return true;
   string markerFile = ResolveJsonFileName(GenerationFileName);
   string json = "";
   if(!ReadJsonFileText(markerFile, json))
   {
      WarnGeneration("generation marker unavailable");
      return false;
   }
   if(GetJsonValue(json, "schema_version") != "sidepath_mt5_generation_v1")
   {
      WarnGeneration("invalid generation schema");
      return false;
   }
   string revisions = ExtractJsonObjectByKey(json, "segment_level_revisions");
   g_cycleGenerationRevision = GetJsonValue(json, "revision");
   g_expectedRevision1 = GetJsonValue(revisions, "L0");
   g_expectedRevision2 = GetJsonValue(revisions, "L1");
   g_expectedRevision3 = GetJsonValue(revisions, "L2");
   g_expectedRevision4 = GetJsonValue(revisions, "L3");
   g_expectedRevision5 = GetJsonValue(revisions, "L4");
   if(g_cycleGenerationRevision == "" || g_expectedRevision1 == "" || g_expectedRevision2 == "" ||
      g_expectedRevision3 == "" || g_expectedRevision4 == "" || g_expectedRevision5 == "")
   {
      WarnGeneration("incomplete generation marker");
      return false;
   }
   for(int stage = 0; stage < 5; stage++)
   {
      if(ActualRevisionForStage(stage) != ExpectedRevisionForStage(stage))
      {
         WarnGeneration("level files are between generations");
         return false;
      }
   }
   return true;
}

bool GenerationSlotReady(int stage)
{
   if(!RequireGenerationConsistency)
      return true;
   bool ready = ActualRevisionForStage(stage) == ExpectedRevisionForStage(stage);
   if(!ready)
      WarnGeneration("active level revision changed during draw cycle");
   return ready;
}

bool GenerationMarkerUnchanged()
{
   if(!RequireGenerationConsistency)
      return true;
   string json = "";
   if(!ReadJsonFileText(ResolveJsonFileName(GenerationFileName), json))
      return false;
   return GetJsonValue(json, "revision") == g_cycleGenerationRevision;
}

bool DrawSidepathSlot(
   const bool showLayer,
   const string slotName,
   const string jsonFileName,
   const string prefix,
   const color lineColor,
   const int lineWidth,
   const ENUM_LINE_STYLE lineStyle,
   string &lastRevision,
   datetime &lastFullReconcile)
{
   if(!showLayer)
   {
      DeleteOldPrefixedObjects(BuildSlotPrefix(prefix, slotName));
      lastRevision = "";
      lastFullReconcile = 0;
      return true;
   }
   return DrawSegmentsFromJsonSlot(slotName, jsonFileName, prefix, lineColor, lineWidth, lineStyle, lastRevision, lastFullReconcile);
}

bool DrawAllSegments()
{
   // 禁用图表对象事件 —— 批量创建/删除几百个对象时，
   // 每个 ObjectCreate/ObjectDelete 都会触发内部事件，
   // 关闭后大幅减少开销，最后一次性 ChartRedraw
   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, false);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, false);

   bool refreshed = false;
   refreshed = DrawSidepathSlot(ShowL0, "L0", JsonFileName1, Prefix1, DefaultColor1, LineWidth1, LineStyle1, g_lastRevision1, g_lastFullReconcile1) || refreshed;
   refreshed = DrawSidepathSlot(ShowL1, "L1", JsonFileName2, Prefix2, DefaultColor2, LineWidth2, LineStyle2, g_lastRevision2, g_lastFullReconcile2) || refreshed;
   refreshed = DrawSidepathSlot(ShowL2, "L2", JsonFileName3, Prefix3, DefaultColor3, LineWidth3, LineStyle3, g_lastRevision3, g_lastFullReconcile3) || refreshed;
   refreshed = DrawSidepathSlot(ShowL3, "L3", JsonFileName4, Prefix4, DefaultColor4, LineWidth4, LineStyle4, g_lastRevision4, g_lastFullReconcile4) || refreshed;
   refreshed = DrawSidepathSlot(ShowL4, "L4", JsonFileName5, Prefix5, DefaultColor5, LineWidth5, LineStyle5, g_lastRevision5, g_lastFullReconcile5) || refreshed;

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);

   if(refreshed)
      ChartRedraw();
   return refreshed;
}

void DrawNextStage()
{
   if(IsStopped())
      return;
   if(g_drawStage == 0 && !PrepareGenerationCycle())
      return;
   if(!GenerationSlotReady(g_drawStage))
   {
      g_drawStage = 0;
      return;
   }

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, false);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, false);

   bool refreshed = false;
   if(g_drawStage == 0)
      refreshed = DrawSidepathSlot(ShowL0, "L0", JsonFileName1, Prefix1, DefaultColor1, LineWidth1, LineStyle1, g_lastRevision1, g_lastFullReconcile1);
   else if(g_drawStage == 1)
      refreshed = DrawSidepathSlot(ShowL1, "L1", JsonFileName2, Prefix2, DefaultColor2, LineWidth2, LineStyle2, g_lastRevision2, g_lastFullReconcile2);
   else if(g_drawStage == 2)
      refreshed = DrawSidepathSlot(ShowL2, "L2", JsonFileName3, Prefix3, DefaultColor3, LineWidth3, LineStyle3, g_lastRevision3, g_lastFullReconcile3);
   else if(g_drawStage == 3)
      refreshed = DrawSidepathSlot(ShowL3, "L3", JsonFileName4, Prefix4, DefaultColor4, LineWidth4, LineStyle4, g_lastRevision4, g_lastFullReconcile4);
   else if(g_drawStage == 4)
      refreshed = DrawSidepathSlot(ShowL4, "L4", JsonFileName5, Prefix5, DefaultColor5, LineWidth5, LineStyle5, g_lastRevision5, g_lastFullReconcile5);

   ChartSetInteger(0, CHART_EVENT_OBJECT_CREATE, true);
   ChartSetInteger(0, CHART_EVENT_OBJECT_DELETE, true);
   if(refreshed)
      ChartRedraw();

   g_drawStage++;
   if(g_drawStage >= 5)
   {
      if(!GenerationMarkerUnchanged())
      {
         WarnGeneration("generation marker changed during draw cycle");
         g_drawStage = 0;
         return;
      }
      PrintFormat("[SIDE_PATH_RUNTIME] DRAW_COMPLETE symbol=%s revs=%s|%s|%s|%s|%s",
                  _Symbol, g_lastRevision1, g_lastRevision2, g_lastRevision3, g_lastRevision4, g_lastRevision5);
      EventKillTimer();
      int refreshInterval = EffectiveRefreshSeconds();
      if(refreshInterval > 0)
         EventSetTimer(refreshInterval);
   }
}

//+------------------------------------------------------------------+
//| 初始化                                                           |
//+------------------------------------------------------------------+
int OnInit()
{
   g_drawStage = 0;
   EventSetMillisecondTimer(50);
   IndicatorSetString(INDICATOR_SHORTNAME, "Chan Sidepath L0-L4");
   PrintFormat("[SIDE_PATH_RUNTIME] INIT symbol=%s period=%s refresh=%d", _Symbol, EnumToString(_Period), EffectiveRefreshSeconds());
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
   if(IsStopped())
      return;

   if(g_drawStage >= 5)
   {
      g_drawStage = 0;
      EventKillTimer();
      EventSetMillisecondTimer(50);
   }
   DrawNextStage();
}

//+------------------------------------------------------------------+
//| 反初始化：取消定时器                                              |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   EventKillTimer();
   // Keep objects across symbol/timeframe switches for the fast cached path,
   // but never leave sidepath-owned objects behind after a real removal,
   // template replacement, recompile, or terminal shutdown.
   if(DeleteObjectsOnRemove && reason != REASON_CHARTCHANGE)
   {
      DeleteOldPrefixedObjects(BuildSlotPrefix(Prefix1, "L0"));
      DeleteOldPrefixedObjects(BuildSlotPrefix(Prefix2, "L1"));
      DeleteOldPrefixedObjects(BuildSlotPrefix(Prefix3, "L2"));
      DeleteOldPrefixedObjects(BuildSlotPrefix(Prefix4, "L3"));
      DeleteOldPrefixedObjects(BuildSlotPrefix(Prefix5, "L4"));
      DeleteOldPrefixedObjects(BuildSlotPrefix(BspPrefix, "BSP"));
      ChartRedraw();
   }
   PrintFormat("[SIDE_PATH_RUNTIME] DEINIT symbol=%s reason=%d", _Symbol, reason);
}
//+------------------------------------------------------------------+
