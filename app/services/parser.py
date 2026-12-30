import asyncio
import logging

import httpx
from google import genai
from google.genai import decisions, errors, interactions, types
from pydantic import ValidationError

from app.core import config
from app.services import prompts
from app.services.schemas import ParsedOrder

logger = logging.getLogger(__name__)
client = genai.Client(
    api_key=config.GEMINI_API_KEY,
    http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
)


async def _preliminary_validity_check(raw_text: str) -> bool | None:
    decision_model = config.DECISION_MODEL
    try:
        decision_instruction = prompts.DECISION_INSTRUCTION
        criteria = decisions.NoulCriteria(
            true_description=prompts.TRUE_DESCRIPTION,
            false_description=prompts.FALSE_DESCRIPTION,
        )
        question = decisions.NoulQuestion(
            instructions=decision_instruction, criteria=criteria
        )
        response = await client.aio.decisions.create(
            model=decision_model,
            input=raw_text,
            questions={"is_valid_order": question},
            timeout=15,
        )

        if isinstance(response, decisions.CreateDecisionResponse):
            if response.answers:
                answer = response.answers.get("is_valid_order")
                if isinstance(answer, decisions.NoulAnswer):
                    if answer.noul < 0.5:
                        logger.debug(
                            "Message ignored as an invalid order with ~%d%% confidence",
                            round(answer.confidence * 100),
                        )
                        return False
                    else:
                        logger.debug(
                            "Message accepted as a valid order request with ~%d%% confidence",
                            round(answer.confidence * 100),
                        )
                        return True
                else:
                    logger.error(
                        "%s is not a valid question response type and could not be interpreted",
                        str(type(answer)),
                    )
                    return None
            else:
                logger.error("Response did not contain an answer")
                return None
        else:
            logger.error(
                "%s is not a valid response type and could not be interpreted",
                str(type(response)),
            )
            return None

    except httpx.HTTPError as err:
        logger.error("%s encountered HTTP error: %s", decision_model, err)

    except errors.APIError as err:
        logger.error("%s encountered API error: %s", decision_model, err)

    except TimeoutError as err:
        logger.error("%s timed out: %s", decision_model, err)

    except ValidationError as err:
        logger.error("%s validation error: %s", decision_model, err)

    return None


async def parse_order_from_text(raw_text: str) -> ParsedOrder:
    models = [config.PARSER_MAIN_MODEL, config.PARSER_FALLBACK_MODEL]
    if await _preliminary_validity_check(raw_text):
        for model_no, model in enumerate(models):
            try:
                system_instruction = prompts.SYSTEM_INSTRUCTION
                interaction = await client.aio.interactions.create(
                    model=model,
                    generation_config={"thinking_level": "low"},
                    input=f"Предоставь полную информацию о следующем заказе: {raw_text}",
                    system_instruction=system_instruction,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": ParsedOrder.model_json_schema(),
                    },
                    store=False,
                    timeout=15,
                )

                if isinstance(interaction, interactions.Interaction):
                    if interaction.output_text:
                        parsed_order = ParsedOrder.model_validate_json(
                            interaction.output_text
                        )
                        logger.info(
                            "Model %s successfully parsed info from order request",
                            model,
                        )
                        return parsed_order
                    else:
                        logger.warning(
                            "Model %s failed to provide output text in response.", model
                        )
                else:
                    logger.warning(
                        "Model %s failed to provide correct response interaction.",
                        model,
                    )

            except httpx.HTTPError as err:
                logger.warning(
                    "Model %s encountered HTTP error: %s%s",
                    model,
                    err,
                    ""
                    if model_no == len(models) - 1
                    else ". Trying " + models[model_no + 1] + " next...",
                )

            except errors.APIError as err:
                logger.warning(
                    "Model %s encountered API error: %s%s",
                    model,
                    err,
                    ""
                    if model_no == len(models) - 1
                    else ". Trying " + models[model_no + 1] + " next...",
                )

            except TimeoutError as err:
                logger.warning("Model %s timed out: %s%s",
                    model,
                    err,
                    ""
                    if model_no == len(models) - 1
                    else ". Trying " + models[model_no + 1] + " next...",
                )

            except ValidationError as err:
                logger.warning(
                    "Model %s validation error: %s%s",
                    model,
                    err,
                    ""
                    if model_no == len(models) - 1
                    else ". Trying " + models[model_no + 1] + " next...",
                )

            if model_no != len(models) - 1:
                await asyncio.sleep(1)

        logger.error("Unable to parse order from text")
        return ParsedOrder()
    else:
        return ParsedOrder()
